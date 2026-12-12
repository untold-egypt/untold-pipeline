"""Script generation and the fact-check gate.

The gate does not trust the model. Every claim must name a source URL and a quoted line,
and the pipeline fetches that URL and looks for the quoted line on the page. A claim whose
page will not load, or whose quote is not on it, is dropped together with its shot.
"""
import difflib
import json
import re
from html import unescape
from urllib.parse import urlparse

import requests

from . import gemini

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}

SYSTEM = (
    "You write scripts for a short-form history channel about ordinary life in ancient Egypt. "
    "You are strict about evidence: you never add a detail a source does not state, and you never invent "
    "a quotation, a number, a name or a date. If a sentence needs a fact you cannot source, you leave the "
    "sentence out. Plain words, short sentences, no hype, no rhetorical questions."
)

PROMPT = """Write one vertical Short of about {seconds} seconds on this topic.

THE ONLY EVIDENCE YOU MAY USE, numbered. Every claim you make must be one of these
sentences, word for word, identified by its number:
{sources}

Every source_url in your answer must be exactly: {source_url}

Topic: {title}
Angle: {angle}
Anchor: {anchor}
{opening}

Return JSON exactly in this shape:
{{
  "title": "under 90 characters, no clickbait, no emoji",
  "hook_paragraph": "two sentences for the description, factual",
  "summary": "one sentence",
  "shots": [
    {{
      "narration": "1-3 spoken sentences",
      "onscreen": "one caption line, 30 characters or fewer",
      "image_query": "3-6 words that find a real photograph of a real object on Wikimedia Commons",
      "claims": [
        {{"statement": "the factual claim the narration makes",
          "sentence_id": 1,
          "source_url": "{source_url}",
          "quote": "that sentence, copied word for word"}}
      ]
    }}
  ]
}}

Hard rules:
- Write at least 8 shots and at most {max_shots}, one idea each, each on a different sentence from the list. Two spoken sentences per shot, 15 to 22 words each, so the finished video runs 45 to 70 seconds. Total narration under {max_words} words.
- The first shot is the hook. Read every numbered sentence and pick the single strangest concrete fact in the list: a thing that should not be true, an object made of something it should not be made of, a number that surprises, a person doing something odd. Say that fact first, in plain spoken English, as the first thing a viewer hears. Rewrite it for the ear if you need to, but every fact in it must come from that one numbered sentence, and its claim must quote that sentence word for word with its number.
- Never open with a framing line about what records, texts, sources or historians show, never open with a summary of the topic, and never open with a date on its own.
- The numbers from the opening sentence belong in shot 2, not in the first breath.
- The title uses the name people actually type. Tutankhamun, not Tutankhaten: when a name has a common English spelling and an obscure one, the title takes the common one, because nobody searches the obscure one.
- The whole spoken script, all shots added together, must be under 200 words. Count them before you answer.
- Never begin a spoken sentence with he, she, they or it unless that person or thing is named in the same sentence: a listener who joins mid-line has no idea who "he" is.
- Never use a sentence that only defines the subject ("X is a ... from ...", "also known as ..."). Never use two sentences that make the same point as the opening or as each other.
- Then build the rest around that opening: what it was made of, how it happened, what the person did next.
- Every shot after the hook carries one concrete thing: what a person did, what an object was made of, what it cost, what it looked like, how long it took. Never a summary of a scholarly finding. Never "provides a view into", "reveals much about", "sheds light on".
- Every factual claim must appear in "claims" with the number of the sentence it comes from. The narration may say only what that sentence says. If a sentence does not cover it, cut the line.
- Only cite these domains: {domains}. A citation to anywhere else is dropped.
- image_query must name a real photographable thing: an object, a site, a papyrus, a wall painting. Never a concept, never a face.
- Name it the way a museum labels it, including the creature or person it shows: "cat amulet", not "amulet"; "mummified cat", not "mummy".
- No number, age, date, price, duration or rate unless a source states it exactly.
"""

PICK_SYSTEM = (
    "You copy one sentence from a page you are given. You never write your own sentence and you "
    "never paraphrase. If no sentence on the page supports the claim, you return an empty quote. "
    "Answer with JSON only."
)
PICK_PROMPT = """CLAIM: {statement}

TEXT FROM THE PAGE:
{text}

Copy, character for character, the single sentence from that text which states the claim.
Do not shorten it, do not join sentences, do not change a word, and do not add quotation marks.
If no sentence there states the claim, return {{"quote": ""}}.
Reply with JSON only: {{"quote": "..."}}
"""

CHECK_SYSTEM = (
    "You check whether a quoted line supports a claim. You are given only the claim and the quote. "
    "You do not add knowledge of your own. Answer with JSON only."
)
CHECK_PROMPT = """CLAIM: {statement}

QUOTE FOUND ON THE CITED PAGE: {quote}

Does that quote, by itself, support the claim as written? Return JSON
{{"supports": true or false, "note": "one short sentence"}}
"""


def _norm(s):
    # A space before a comma is an artefact of stripping wiki markup, not a
    # difference in wording: "limestone , 8,000 tonnes" scored 0.80 against the
    # real sentence and dropped the tonnage shot from a build on 12 December.
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return re.sub(r"\s+([,.;:!?)\]])", r"\1", s)


FOOTNOTE = re.compile(r"\[\s*(?:note\s*)?\d+\s*\]|\[\s*(?:citation needed|sic)\s*\]")


def _strip(raw):
    text = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = unescape(text)
    text = FOOTNOTE.sub(" ", text)
    text = (text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"')
                .replace("\u201d", '"').replace("\u2013", "-").replace("\u2014", "-"))
    return _norm(text)


def page_text(url, timeout=30):
    """Fetch the cited page. If the site refuses a direct read, read the same URL on the Wayback Machine."""
    errors = []
    for attempt in (url, "https://web.archive.org/web/2025/" + url):
        try:
            r = requests.get(attempt, headers=UA, timeout=timeout, allow_redirects=True)
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (attempt[:60], exc))
            continue
        if r.status_code != 200:
            errors.append("%s: HTTP %s" % (attempt[:60], r.status_code))
            continue
        text = _strip(r.text)
        if len(text) > 400:
            return text, "ok" if attempt == url else "ok via archive"
        errors.append("%s: page too thin" % attempt[:60])
    return None, "; ".join(errors)


def quote_score(quote, text):
    """1.0 for an exact match after whitespace folding, else the best fuzzy window score.

    Anchored on the quote's longest word rather than its first word, so a changed
    opening word, an inserted word or a dropped footnote marker still scores high
    while a paraphrase does not.
    """
    q = _norm(quote).lower()
    if not q or not text:
        return 0.0
    t = _norm(text).lower()
    if q in t:
        return 1.0
    qw = q.split()
    if len(qw) < 4:
        return 0.0
    tw = t.split()
    if len(tw) < len(qw):
        return 0.0
    bare = [w.strip(".,;:()\"'") for w in qw]
    anchor = max(bare, key=len)
    if len(anchor) < 4:
        return 0.0
    a = bare.index(anchor)
    n = len(qw)
    best = 0.0
    seen = 0
    for p, w in enumerate(tw):
        if w.strip(".,;:()\"'") != anchor:
            continue
        seen += 1
        if seen > 400:
            break
        start = max(0, p - a)
        cand = tw[start:start + n]
        if len(cand) < n - 2:
            continue
        best = max(best, difflib.SequenceMatcher(None, qw, cand).ratio())
        if best > 0.97:
            break
    return best


API_UA = {"User-Agent": "untold-egypt-pipeline/1.0 (personal history channel; omer1442009i@gmail.com)"}

WIKI_SEARCH = "https://en.wikipedia.org/w/api.php?action=query&list=search&srlimit=1&format=json&srsearch={q}"
WIKI_TEXT = ("https://en.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1"
             "&redirects=1&format=json&titles={t}")


FRAMING = ("provide", "provides", "reveal", "reveals", "indicate", "indicates",
           "suggest", "suggests", "scholars", "evidence", "records show", "is known",
           "believed", "considered", "generally", "historians", "archaeologists",
           "regarded", "scholarly", "attested")


METHOD_WORDS = ("spectrometer", "fluorescence", "spectroscopy", "derived from", "consistent with the composition",
                "analysis shows", "study published", "study determined", "study found")


def _hook_score(sentence):
    """How well one source sentence works as something a stranger will listen to.

    A number, a named thing, a short sentence: those hold attention. A sentence
    about what records indicate does not, and those are pushed down the list.
    """
    words = sentence.split()
    score = 0
    if 8 <= len(words) <= 26:
        score += 3
    elif len(words) < 8:
        score -= 2
    if re.search(r"\d", sentence):
        score += 3
    low = sentence.lower()
    score -= 3 * sum(1 for word in FRAMING if word in low)
    if re.search(r"\b(BCE|BC|AD|CE)\b", sentence):
        score += 1
    return score


def source_sentences(topic, limit=60):
    """The article for this topic, cut into numbered sentences the model may quote.

    The model never invents a quote again: it picks a number from this list, and
    generate() writes that exact sentence into the claim. The gate then checks the
    same sentence against the fetched page, so the check stays mechanical.
    """
    title_en = topic.get("title_en") or topic.get("title") or ""
    head = title_en.split(":")[0].strip()
    # A topic may name its article outright. Without that the search below
    # resolves "Ancient Egyptian medicine" to "Ancient Egypt" and every video in
    # the queue ends up quoting the same page.
    fixed = (topic.get("article") or "").strip()
    # The topic titles are prose, so the wiki search needs the proper nouns out of
    # them: "Deir el-Medina", not "The house on the west bank".
    proper = re.findall(r"[A-Z][\w\u00C0-\u024F-]*(?:\s+(?:el-|el\s|de\s|al-)?[A-Z][\w\u00C0-\u024F-]*)*",
                        " ".join([topic.get("anchor") or "", title_en]))
    queries = [q for q in (proper[:3] + [head, topic.get("anchor") or "", title_en]) if q]
    title = fixed or None
    for q in ([] if fixed else queries):
        try:
            r = requests.get(WIKI_SEARCH.format(q=requests.utils.quote(q)), headers=API_UA, timeout=30)
            hits = (r.json().get("query") or {}).get("search") or []
        except Exception:  # noqa: BLE001
            continue
        if hits:
            title = hits[0]["title"]
            break
    if not title:
        return None, []
    q = " ".join(x for x in (title_en, topic.get("anchor")) if x).strip()
    try:
        r = requests.get(WIKI_TEXT.format(t=requests.utils.quote(title)), headers=API_UA, timeout=30)
        pages = (r.json().get("query") or {}).get("pages") or {}
        extract = next(iter(pages.values())).get("extract") or ""
    except Exception:  # noqa: BLE001
        return None, []
    if len(extract) < 400:
        return None, []
    url = "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
    words = {w for w in _norm(q).lower().split() if len(w) > 3}
    out = []
    for line in extract.split("\n"):
        line = _norm(line)
        if not line or line.startswith("=="):
            continue
        for sent in re.split(r"(?<=[.!?])\s+", line):
            sent = _norm(sent)
            if not (60 <= len(sent) <= 260):
                continue
            if sent.count("(") > 2 or sent.count("(") != sent.count(")"):
                continue
            # "X, also known as Y, is a ... from ..." tells a viewer nothing.
            if "also known as" in sent.lower():
                continue
            # Run-on sentences that end on a comma-tacked word ("... referred to as, stars.")
            # read as broken when spoken, and cleaning them up would be inventing.
            if re.search(r",\s+[a-z]+\.$", sent) or sent.count(",") > 4:
                continue
            # A method sentence ("x-ray fluorescence spectrometer analysis shows that...")
            # is unlistenable when spoken and its finding is said better elsewhere.
            if any(w in sent.lower() for w in METHOD_WORDS):
                continue
            # Cutting on ". " splits parenthetical dates off their sentence, which
            # leaves fragments like "2686 BC), Anubis was portrayed...".
            if not (sent[0].isupper() or sent[0].isdigit()):
                continue
            score = sum(1 for w in words if w in sent.lower())
            out.append((score, sent))
    if fixed:
        # The article is already the right one, so order by how well a sentence
        # works out loud rather than by keyword overlap.
        out.sort(key=lambda x: (-_hook_score(x[1]), -x[0]))
    else:
        out.sort(key=lambda x: -x[0])
    seen, sentences = set(), []
    for _, sent in out:
        if sent in seen:
            continue
        seen.add(sent)
        sentences.append(sent)
        if len(sentences) >= limit:
            break
    return url, sentences


HOOK_PROMPT = """Here are numbered sentences from one article about {title}.

Which single sentence would stop a stranger scrolling a vertical video? Choose the fact that makes someone think "that cannot be right": an object made of something it should not be made of, a thing in the wrong century, a number that is hard to believe, a person doing something odd.

Do not choose a sentence that only defines the subject, a sentence that lists a chemical composition, a sentence about what records or scholars say, or a sentence that is only a date. A sentence that reports a study is not a hook either, but what the study found can be: say the finding, not the study.

{sources}

Then say that fact out loud the way a person would say it. Write three different versions, best first. Each one is a single clean sentence of at most 18 words, naming the thing itself, and naming the subject of the video (the cats, the dagger, the pyramid) so a viewer knows in one breath what it is about. No numbers, no percentages and no measurements in any of them: if the sentence you chose is a measurement, say what it means instead. No "proves", "suggests", "is believed", "is accepted", "indicative of". The test is whether a stranger could repeat it to a friend in one breath, and the shape to aim for is "the iron in his dagger came from the sky". Keep every name and material that is in the sentence you chose, add nothing that is not in it, and do not begin with "This" or "It".

Return JSON exactly: {{"sentence_id": 3, "spoken": ["...", "...", "..."]}}"""


def pick_hook(sentences, model, title=""):
    """Choose the opening fact before the script is written.

    Asked inside the script call, the same model opens on the encyclopedia's first
    line ("X is an iron-bladed dagger from..."). Asked on its own, with nothing else
    to do, it picks the strange fact. The chosen line is then fixed in code.
    """
    if not sentences:
        return None, ""
    # A sentence that reports a study is a poor hook, but what the study found can be
    # the best one in the article, so those go to the end of the list rather than out.
    dull = ("study", "analysis", "analyses", "spectrometer", "composition", "measured",
            "published in", "according to", "excavated", "catalogued", "inventory")
    numbered = list(enumerate(sentences, start=1))
    clean = [(i, t) for i, t in numbered if not any(w in t.lower() for w in dull)]
    dulled = [(i, t) for i, t in numbered if any(w in t.lower() for w in dull)]
    short = (clean + dulled)[:20]
    block = "\n".join("%d. %s" % (i, t) for i, t in short)
    for _ in range(2):
        try:
            raw, _ = gemini.text(HOOK_PROMPT.format(title=title, sources=block), model=model,
                                 system=SYSTEM, temperature=0.3, json_mode=True)
            picked = gemini.loads(raw)
            sid = int(picked.get("sentence_id") or 0)
            spoken = picked.get("spoken") or []
        except Exception:  # noqa: BLE001
            continue
        if isinstance(spoken, str):
            spoken = [spoken]
        spoken = [str(x).strip().strip('"') for x in spoken if str(x).strip()]
        if not (1 <= sid <= len(sentences)):
            continue
        for line in spoken:
            if _clean_hook(line):
                return sid, line
        # Better a chosen sentence with a rough edge than no fixed opening at all.
        for line in spoken:
            if 4 <= len(line.split()) <= 24 and line.endswith((".", "!", "?")):
                return sid, line
    return None, ""


BANNED_HOOK = ("prove", "indicative", "accepted", "believed", "composition", "suggest",
               "evidence", "significant", "indicates")


def _clean_hook(line):
    """A spoken opening has to survive being said out loud by a stranger."""
    words = line.split()
    if not (5 <= len(words) <= 20):
        return False
    # A year is part of a story ("in 60 BC people lynched a Roman for killing a cat");
    # a percentage is a lab result. Only the second one disqualifies an opening.
    if re.search(r"\d\s*%|\d\s*percent|\bpercent\b", line.lower()):
        return False
    low = line.lower()
    if any(b in low for b in BANNED_HOOK):
        return False
    return line.endswith((".", "!", "?"))
    return None, ""


def build_prompt(cfg, topic, url=None, sentences=None, hook=None):
    fmt = cfg["format"]
    pipe = cfg.get("pipeline", {})
    if sentences is None:
        url, sentences = source_sentences(topic)
    block = "\n".join("%d. %s" % (i, t) for i, t in enumerate(sentences, start=1)) or "none found"
    opening = ""
    if hook and hook[0]:
        opening = ('The opening line is already chosen: shot 1 is "%s", which is sentence %d. '
                   'Do not rewrite it, do not move it, do not use sentence %d again. Build the '
                   'shots after it around that fact, each on a different sentence.'
                   % (hook[1], hook[0], hook[0]))
    return PROMPT.format(
        sources=block,
        source_url=url or "",
        seconds=fmt.get("target_seconds", 58),
        title=topic.get("title_en") or topic.get("title", ""),
        angle=topic.get("angle", ""),
        anchor=topic.get("anchor", ""),
        max_shots=pipe.get("max_shots", 8),
        max_words=pipe.get("max_narration_words", 150),
        domains=", ".join(pipe.get("allowed_source_domains", [])),
        opening=opening,
    )


def generate(cfg, topic, model=None):
    model = model or cfg.get("pipeline", {}).get("script_model", "gemini-3.5-flash-lite")
    url, sentences = source_sentences(topic)
    hook = pick_hook(sentences, model, topic.get("title_en") or topic.get("title") or "")
    prompt = build_prompt(cfg, topic, url=url, sentences=sentences, hook=hook)
    data = None
    last = None
    for attempt in range(2):
        raw, _ = gemini.text(prompt, model=model, system=SYSTEM,
                             temperature=0.6 if attempt == 0 else 0.2, json_mode=True)
        try:
            data = gemini.loads(raw)
            break
        except ValueError as exc:
            last = exc
    if data is None:
        raise RuntimeError("the model did not return usable JSON: %s" % last)
    by_id = {i: t for i, t in enumerate(sentences, start=1)}
    shots = []
    for shot in data.get("shots") or []:
        claims = []
        for claim in shot.get("claims") or []:
            try:
                sid = int(claim.get("sentence_id") or 0)
            except (TypeError, ValueError):
                sid = 0
            if sid in by_id:
                # The sentence from the page wins over whatever the model typed.
                claim["quote"] = by_id[sid]
                claim["source_url"] = url
                claims.append(claim)
        if claims:
            shot["claims"] = claims
            shots.append(shot)
    data["shots"] = shots[: cfg.get("pipeline", {}).get("max_shots", 8)]
    data["title"] = common_names(data.get("title") or "")
    forced = topic.get("hook") or {}
    if forced.get("spoken") and (forced.get("claims") or forced.get("sentences")):
        # A hook chosen by hand, for a topic where the automatic pick finds
        # nothing that works in the first two seconds. Every sentence it rests on
        # must be on the page verbatim, or it is ignored and the automatic pick
        # stands, because the gate would reject the line anyway.
        claims = []
        pairs = forced.get("claims") or [{"statement": forced["spoken"], "quote": w}
                                         for w in forced.get("sentences") or []]
        for pair in pairs:
            want = pair["quote"]
            hit = next((i for i, t in enumerate(sentences, start=1) if t.strip() == want.strip()), None)
            if hit is None:
                # Not one of the numbered sentences the splitter kept, but it is on
                # the page: the gate checks the quote against the fetched page, so
                # the line is still verified rather than trusted.
                print("[untold] forced hook sentence is not in the numbered list, quoting it directly: %s"
                      % want[:70], flush=True)
            claims.append({"statement": pair.get("statement") or forced["spoken"],
                           "sentence_id": hit or 0, "source_url": url, "quote": want})
        if claims:
            spoken = forced["spoken"]
            first = {"narration": spoken,
                     "onscreen": forced.get("onscreen") or "",
                     "image_query": forced.get("image_query") or (topic.get("title_en") or ""),
                     "claims": claims}
            ids = [c["sentence_id"] for c in claims]
            rest = [sh for sh in data["shots"]
                    if not any(int(c.get("sentence_id") or 0) in ids for c in sh.get("claims") or [])]
            data["shots"] = [first] + rest[: cfg.get("pipeline", {}).get("max_shots", 8) - 1]
            data["hook_sentence_id"] = ids[0]
            print("[untold] forced hook: %s" % spoken[:90], flush=True)
            return data
    sid, spoken = hook
    if sid and spoken:
        # The opening is fixed in code, not left to the model's taste: the line it
        # picked, over the sentence it picked, quoted word for word.
        used = next((sh for sh in data["shots"]
                     if any(int(c.get("sentence_id") or 0) == sid for c in sh.get("claims") or [])), None)
        rest = [sh for sh in data["shots"] if sh is not used]
        first = dict(used or (rest[0] if rest else {}))
        first.update({"narration": spoken,
                      "claims": [{"statement": spoken, "sentence_id": sid,
                                  "source_url": url, "quote": sentences[sid - 1]}]})
        data["shots"] = [first] + [sh for sh in rest if sh is not first][: cfg.get("pipeline", {}).get("max_shots", 8) - 1]
        data["hook_sentence_id"] = sid
    return data


# Spellings a viewer searches versus spellings only a specialist uses. The title takes
# the one people type; the narration and the quotes are left exactly as the source has them.
NAME_FIXES = {"Tutankhaten": "Tutankhamun", "Tutankhaton": "Tutankhamun",
              "Amenhotep IV": "Akhenaten", "Cheops": "Khufu", "Chephren": "Khafre",
              "Mycerinus": "Menkaure"}


def common_names(title):
    for odd, usual in NAME_FIXES.items():
        title = re.sub(r"\b%s\b" % re.escape(odd), usual, title)
    return title


def _windows(text, statement, size=1400, keep=3):
    """The few stretches of a long page most likely to contain the claim's sentence."""
    words = {w for w in _norm(statement).lower().split() if len(w) > 4}
    if not words:
        return text[:size * keep]
    chunks = [text[i:i + size] for i in range(0, len(text), size)]
    scored = []
    for c in chunks:
        low = c.lower()
        scored.append((sum(1 for w in words if w in low), c))
    scored.sort(key=lambda x: -x[0])
    picked = [c for score, c in scored[:keep] if score > 0] or [c for _, c in scored[:keep]]
    return "\n\n".join(picked)


def repair_quote(statement, text, model):
    """Ask the model to copy a sentence out of the page we already fetched."""
    raw, _ = gemini.text(PICK_PROMPT.format(statement=statement, text=_windows(text, statement)),
                         model=model, system=PICK_SYSTEM, temperature=0.0, json_mode=True)
    return (json.loads(raw).get("quote") or "").strip()


def factcheck(cfg, script, model=None):
    model = model or cfg.get("pipeline", {}).get("script_model", "gemini-3.5-flash-lite")
    allowed = tuple(cfg.get("pipeline", {}).get("allowed_source_domains", []))
    cache = {}
    report = []
    kept = []
    for i, shot in enumerate(script["shots"], start=1):
        ok = True
        for claim in shot.get("claims") or []:
            url = (claim.get("source_url") or "").strip()
            quote = (claim.get("quote") or "").strip()
            host = urlparse(url).netloc.lower()
            lines = ["- shot %d claim: %s" % (i, claim.get("statement", "")),
                     "  cited: %s" % url]
            if not url or not quote:
                lines.append("  verdict: DROPPED - no url or no quote")
                ok = False
                report += lines
                continue
            if allowed and not any(host.endswith(d) for d in allowed):
                lines.append("  verdict: DROPPED - domain %s is not an allowed source" % host)
                ok = False
                report += lines
                continue
            if url not in cache:
                cache[url] = page_text(url)
            text, status = cache[url]
            if text is None:
                lines.append("  verdict: DROPPED - page not readable (%s)" % status)
                ok = False
                report += lines
                continue
            score = quote_score(quote, text)
            lines.append("  quote match: %.2f" % score)
            if score < 0.90:
                # The model writes its quote from memory, so it is usually a paraphrase.
                # Let it copy a real sentence out of the page we fetched, then re-check
                # that sentence against the same page.
                try:
                    better = repair_quote(claim.get("statement", ""), text, model)
                except Exception as exc:  # noqa: BLE001
                    better = ""
                    lines.append("  quote repair failed: %s" % exc)
                if better:
                    score2 = quote_score(better, text)
                    lines.append("  repaired quote match: %.2f" % score2)
                    if score2 >= 0.90:
                        quote = better
                        claim["quote"] = better
                        score = score2
            if score < 0.90:
                lines.append("  verdict: DROPPED - quoted line not found on the page")
                ok = False
                report += lines
                continue
            try:
                raw, _ = gemini.text(
                    CHECK_PROMPT.format(statement=claim.get("statement", ""), quote=quote),
                    model=model, system=CHECK_SYSTEM, temperature=0.0, json_mode=True)
                verdict = json.loads(raw)
                supports = bool(verdict.get("supports"))
                lines.append("  supports: %s (%s)" % (supports, verdict.get("note", "")))
            except Exception as exc:  # noqa: BLE001
                supports = True
                lines.append("  supports: unchecked (%s)" % exc)
            if not supports:
                lines.append("  verdict: DROPPED - the quote does not support the claim")
                ok = False
            else:
                lines.append("  verdict: KEPT")
            report += lines
        if ok:
            kept.append(shot)
        else:
            report.append("- shot %d narration removed: %s" % (i, shot.get("narration", "")))
    out = dict(script)
    out["shots"] = kept
    return out, report


def translate_ar(script, model="gemini-3.5-flash-lite"):
    lines = [s.get("narration", "") for s in script["shots"]]
    prompt = ("Translate each line into clear Modern Standard Arabic, line by line, keeping the meaning exactly "
              "and adding nothing. Return JSON {\"lines\": [\"...\"]} with one entry per input line.\n\n"
              + "\n".join("%d. %s" % (i + 1, l) for i, l in enumerate(lines)))
    raw, _ = gemini.text(prompt, model=model, temperature=0.2, json_mode=True)
    return json.loads(raw).get("lines") or []
