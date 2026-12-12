"""Real historical images from Wikimedia Commons, with licence and credit. No generated images."""
import re
import time

import requests

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "UntoldEgyptPipeline/1.0 (personal history channel; omer1442009i@gmail.com)"}
OK_LICENCE_HINTS = ("public domain", "cc0", "cc by", "cc-by", "pd-", "pd ",
                     "copyrighted free use")


def _strip_html(s):
    # A space, not nothing: the metadata often holds two names in separate tags,
    # and gluing them together produced credits like "Anonymous (Egypt)Unknown author".
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


STOP = {"the", "a", "an", "of", "in", "on", "and", "with", "from", "at", "for", "to", "by",
        "or", "its", "his", "her", "that", "this"}


# Words that say what kind of picture it is, not what it is a picture of. A query
# made only of these cannot be checked any further.
GENERIC = {"diary", "document", "documents", "papyrus", "manuscript", "fragment", "specimen",
           "sample", "photo", "photograph", "view", "museum", "collection", "file", "page",
           "image", "picture", "ancient", "egypt", "egyptian", "detail", "closeup", "close"}


def _query_words(query):
    words = [w.strip(",:;.?!'\"()[]-/") for w in (query or "").lower().split()]
    return [w for w in words if len(w) > 2 and w not in STOP]


def _named_words(query):
    return [w for w in _query_words(query) if w not in GENERIC and len(w) > 3]


def _specific(cand, query):
    """Does the picture name the thing the query actually names?

    "Diary of Merer papyrus" matched a 19th-century ship's logbook on Commons
    because both are diaries. The word that identifies the thing has to be
    there, or the shot is better off without a picture.
    """
    named = _named_words(query)
    if not named:
        return True
    # The title is the object's own name, and one shared word is not enough:
    # "mortar" alone matched a cannon in Quebec City, "wadi" alone matched a whale
    # fossil. Two of the words the query actually names, or one when the query
    # only names one, is what separates the object from a coincidence.
    title = (cand.get("title", "") or "").lower()
    hits = sum(1 for w in named if w in title)
    return hits >= min(2, len(named))


def _match_score(cand, query):
    """How many of the query's own words the picture actually names.

    The first Commons hit that passes licence and width is not the picture of the
    thing that was asked for: a search for cat amulets returns an amulet of a
    different god first. Ranking by the words in the file's own title and
    description is what keeps a video about cats from showing no cats at all.
    """
    words = [w.strip(",:;.?!'\"()[]-/") for w in (query or "").lower().split()]
    words = [w for w in words if len(w) > 2 and w not in STOP]
    if not words:
        return 0
    hay = " ".join([cand.get("title", ""), cand.get("description", "")]).lower()
    return sum(1 for w in words if w in hay)


def search(query, limit=12, width=1600, timeout=40):
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": limit,
        "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": width,
    }
    r = requests.get(API, params=params, headers=UA, timeout=timeout)
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    out = []
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}

        def field(name):
            return _strip_html((meta.get(name) or {}).get("value", ""))

        licence = field("LicenseShortName")
        if not any(h in licence.lower() for h in OK_LICENCE_HINTS):
            continue
        if int(info.get("width") or 0) < 1200:
            continue
        # Graphics, not photographs. A transparent PNG rendered as a blank white
        # frame in the middle of the cats video on 11 December.
        if page.get("title", "").lower().endswith((".png", ".svg", ".gif")):
            continue
        out.append({
            "title": page.get("title", ""),
            "url": info.get("thumburl") or info.get("url"),
            "page": "https://commons.wikimedia.org/wiki/" + page.get("title", "").replace(" ", "_"),
            "licence": licence,
            "artist": field("Artist") or "",
            "credit_field": field("Credit") or field("Attribution") or "",
            "description": field("ImageDescription")[:300],
            "width": info.get("width"),
            "height": info.get("height"),
        })
    return out


def fetch(query, dest, prefer_portrait=True, timeout=90, subject=None):
    """Try the query, then progressively shorter versions of it, so one stray word cannot lose the shot."""
    words = query.split()
    tries = [query]
    if len(words) > 3:
        tries.append(" ".join(words[:-1]))
    if len(words) > 2:
        tries.append(" ".join(words[:2]))
    wanted = _named_words(query)
    subj = [w.lower() for w in (subject or []) if w]

    def on_subject(cand):
        title = (cand.get("title", "") or "").lower()
        return any(w in title for w in subj)

    def hits(cand, named):
        title = (cand.get("title", "") or "").lower()
        return sum(1 for w in named if w in title)

    def acceptable(cand, named):
        if on_subject(cand):
            return True
        return hits(cand, named) >= min(2, len(named) or 2)

    # Commons full-text search answers a long phrase with almost nothing, so a
    # query that names something specific is tried, and if nothing on the page
    # matches it the shorter forms are tried before giving up. A shorter form is
    # only used if it still names something: "Diary of Merer" must never fall
    # back to "Diary of", which is how a 19th-century ship's log got in.
    kept, used, named = [], query, wanted
    for q in tries:
        cands = search(q)
        if not cands:
            continue
        q_named = _named_words(q)
        if wanted and not q_named:
            continue
        good = [c for c in cands if acceptable(c, q_named)]
        if good:
            kept, used, named = good, q, q_named
            break
    if not kept:
        return None
    kept.sort(key=lambda c: (0 if on_subject(c) else 1, -hits(c, named)))
    if prefer_portrait:
        kept.sort(key=lambda c: 0 if (c["height"] or 0) >= (c["width"] or 0) else 1)
    top = kept
    pick = top[0]
    # Wikimedia throttles bursts, so back off instead of failing the whole run.
    last = None
    for attempt in range(4):
        r = requests.get(pick["url"], headers=UA, timeout=timeout)
        if r.status_code == 200:
            dest.write_bytes(r.content)
            pick["path"] = str(dest)
            return pick
        last = r
        if r.status_code in (429, 503):
            time.sleep(10 * (attempt + 1))
            continue
        break
    last.raise_for_status()
    pick["path"] = str(dest)
    return pick


MUSEUMS = ("Museo Egizio", "British Museum", "Metropolitan Museum", "Louvre", "Brooklyn Museum",
           "Agyptisches Museum", "Rijksmuseum", "Petrie Museum", "Oriental Institute")


def maker(img):
    """Name the photographer or the holding museum. A licence alone is not a credit."""
    for candidate in (img.get("artist"), img.get("credit_field")):
        cand = re.sub(r"\s+", " ", candidate or "").strip()
        if cand and cand.lower() not in ("unknown", "unknown author", "anonymous"):
            return cand[:70]
    title = img.get("title", "")
    for museum in MUSEUMS:
        if museum.lower() in title.lower():
            return museum
    return ""


def credit_line(img, template="{artist} / Wikimedia Commons / {licence}"):
    return template.format(artist=maker(img) or "Wikimedia Commons",
                           licence=img.get("licence", ""))

def fetch_exact(title, dest, timeout=90):
    """Download one named Commons file by its exact page title.

    The picker matches query words against titles, which is right for a search
    and wrong for a picture already chosen by hand: "mortar" once landed on a
    cannon in Quebec City. A pinned file skips the search entirely, but its
    licence still has to be one this channel may use.
    """
    r = requests.get(API, params={"action": "query", "format": "json", "prop": "imageinfo",
                                  "iiprop": "url|size|extmetadata", "iiurlwidth": 1400,
                                  "titles": title},
                     headers=UA, timeout=timeout)
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        if not info:
            continue
        meta = info.get("extmetadata") or {}

        def field(name):
            return _strip_html((meta.get(name) or {}).get("value", ""))

        licence = field("LicenseShortName")
        if not any(h in licence.lower() for h in OK_LICENCE_HINTS):
            return None
        url = info.get("thumburl") or info.get("url")
        if not url:
            return None
        cand = {
            "title": page.get("title", ""),
            "url": url,
            "page": "https://commons.wikimedia.org/wiki/" + page.get("title", "").replace(" ", "_"),
            "licence": licence,
            "artist": field("Artist") or "",
            "credit_field": field("Credit") or field("Attribution") or "",
            "description": field("ImageDescription")[:300],
            "width": info.get("width"),
            "height": info.get("height"),
        }
        got = requests.get(url, headers=UA, timeout=timeout)
        got.raise_for_status()
        dest.write_bytes(got.content)
        cand["path"] = str(dest)
        return cand
    return None
