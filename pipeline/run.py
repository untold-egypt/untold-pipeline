"""One entry point. Poll the trigger, produce one Short, publish it, prove it is live."""
import argparse
import os
import re
import json
import sys
import time
from pathlib import Path

from . import config, gemini, images, quota, render, script, state, telegram, youtube
from . import narration as narrator

CATEGORY_EDUCATION = "27"

# A claimed request is retried on later fires until it publishes or is reported.
MAX_ATTEMPTS = 3


def _pending():
    return state.load("pending", {}) or {}


def _save_pending(data):
    state.save("pending", data or {})


STOP = {"ancient", "egypt", "egyptian", "the", "and", "was", "were", "from", "that", "this",
        "made", "with", "his", "her", "for", "how", "why", "what", "actually", "about", "into"}


def msg(cfg, key, **kw):
    """Every word the bot says to him is Egyptian Arabic, from the series config."""
    table = cfg.get("messages_ar") or {}
    text = table.get(key) or {"started": "بدأت.", "empty": "مفيش حاجة اتنشرت.",
                              "failed": "وقفت: {error}", "live": "{url}"}[key]
    return text.format(**kw)


def log(msg):
    print("[untold] " + msg, flush=True)


def require_room():
    """Stop before building anything the channel cannot upload.

    The cap is the channel's, not ours, and the API only says so after a build
    has been paid for. Counting our own ledger first keeps a spent day from
    turning into a wasted video, and keeps a run from claiming it published
    something YouTube refused.
    """
    used = len(quota.recent())
    if used >= quota.CAP:
        when = quota.oldest_expiry()
        tail = (" The oldest of them stops counting at %s UTC."
                % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))) if when else ""
        raise SystemExit(
            "blocked by the upload cap: %d uploads in the last %d hours (limit %d). "
            "Nothing was built and nothing was published.%s" % (used, quota.WINDOW // 3600, quota.CAP, tail))


def mark_published(topic_id, video_id):
    """Close a topic out after its upload is confirmed."""
    if not topic_id:
        return
    data = config.topics()
    for t in data.get("topics", []):
        if t.get("id") == topic_id:
            t["used"] = True
            t["status"] = "published"
            t["video_id"] = video_id
            t["published_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    data["next_id"] = next((t["id"] for t in data.get("topics", []) if not t.get("used")), None)
    config.save_topics(data)
    log("topic %s marked published" % topic_id)


def pick_topic(data, override=None):
    topics = data.get("topics", [])
    if override:
        # "Title | Wikipedia article" pins the article for a one-off, the same way
        # a queued topic can carry an "article" field.
        title, _, article = override.partition("|")
        title, article = title.strip(), article.strip()
        return {"id": "ADHOC", "title_en": title, "angle": title, "article": article,
                "anchor": "", "status": "queued", "used": False}
    nid = data.get("next_id")
    if nid:
        for t in topics:
            if t.get("id") == nid and not t.get("used"):
                return t
    for t in topics:
        if not t.get("used"):
            return t
    return None


def build_description(cfg, data, credits):
    """A description built from this video, not from the template alone.

    Identical descriptions across a run of uploads is the shape the duplicate
    filters act on, so the opening line and the scene captions lead it.
    """
    opening = (data.get("shots") or [{}])[0].get("narration", "")
    scenes = [s.get("onscreen", "").strip() for s in data.get("shots") or []]
    scenes = [c for c in scenes if c]
    body = cfg["description_template"].format(
        hook_paragraph=data.get("hook_paragraph", data.get("summary", "")),
        sources="\n".join("- " + s for s in data.get("sources_used", [])) or "- see images",
        image_credits="; ".join(credits) or "none",
    )
    lines = [opening, ""] if opening else []
    if scenes:
        lines += ["In this video: " + " / ".join(scenes), ""]
    return "\n".join(lines) + body


def tags_for(cfg, topic, data):
    """Tags that describe this video, plus the series ones."""
    base = list((cfg.get("upload") or {}).get("tags") or ["ancient egypt", "history", "shorts"])
    text = " ".join([topic.get("title_en") or "", data.get("title") or ""]).lower()
    words = [w.strip(",:;.?!'\"()") for w in re.split(r"\s+", text)]
    extra = [w for w in words if len(w) > 3 and w not in STOP and w not in base]
    seen, tags = set(), []
    for t in base + extra[:6]:
        if t and t not in seen:
            seen.add(t)
            tags.append(t)
    return tags[:15]


ORPHAN = ("he", "she", "they", "it", "his", "her", "their", "its", "him", "them",
          "the former", "the latter", "this man", "this woman")


def _drop_orphan_sentences(data):
    """Remove a spoken sentence that opens with a pronoun nobody introduced.

    "He estimated the number of workers at 360,000" is unlistenable: the listener
    never heard who he is. The prompt asks the model not to write it, and this is
    the belt to that braces, because it reached a build on 12 December anyway.
    """
    import re as _re
    for shot in data.get("shots") or []:
        text = (shot.get("narration") or "").strip()
        if not text:
            continue
        parts = _re.split(r"(?<=[.!?])\s+", text)
        keep = [p for p in parts
                if not _re.match(r"(?i)^(%s)\b" % "|".join(ORPHAN), p.strip())]
        if len(keep) != len(parts):
            log("dropped %d sentence(s) that opened with an orphan pronoun"
                % (len(parts) - len(keep)))
        if keep:
            shot["narration"] = " ".join(keep)
        else:
            shot["narration"] = ""
    data["shots"] = [s for s in data.get("shots") or [] if (s.get("narration") or "").strip()]
    return data


def produce(cfg, topic, workdir, dry_run=False):
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    pipe = cfg.get("pipeline", {})
    voice = cfg["narration"]["voice"]
    tts_model = pipe.get("tts_model", "gemini-2.5-flash-preview-tts")
    script_model = pipe.get("script_model", "gemini-3.5-flash-lite")

    if os.environ.get("NO_CLIPS") == "1":
        topic = dict(topic)
        topic.pop("clips", None)
        log("clips switched off for this run: still-only cut")
    if topic.get("clips") and not (topic.get("fixed_script") or {}).get("shots"):
        # Footage is made for one exact set of words. If a rebuild were allowed to
        # write a new script, the clips would end up under narration they were not
        # made for, and nothing downstream would notice.
        raise RuntimeError("topic %s has clips but no frozen script; freeze the script "
                           "before building with clips" % (topic.get("id") or "?"))

    log("script: %s" % (topic.get("title_en") or topic.get("title")))
    cache = workdir / "script.json"
    if cache.exists():
        # Resume after an interrupted run: the same script, so the narration already
        # generated for it still matches.
        data = json.loads(cache.read_text(encoding="utf-8"))
        log("reused the script from the interrupted run")
    else:
        fixed = topic.get("fixed_script")
        if fixed and fixed.get("shots"):
            # A frozen script: the model writes a different script every run, and
            # a video that has to sit under three specific clips cannot move.
            # The fact-check below still runs on every claim.
            data = {"title": fixed.get("title") or topic.get("title_en") or "",
                    "shots": [dict(sh) for sh in fixed["shots"]]}
            log("using the frozen script (%d shots)" % len(data["shots"]))
        else:
            data = script.generate(cfg, topic, model=script_model)
        cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    words = sum(len((s.get("narration") or "").split()) for s in data["shots"])
    log("%d shots, %d words" % (len(data["shots"]), words))
    if not data["shots"]:
        raise RuntimeError("the model returned no shots")
    if words > pipe.get("max_narration_words", 150) * 1.25:
        raise RuntimeError("script too long: %d words" % words)

    _drop_orphan_sentences(data)

    log("fact-check")
    data, report = script.factcheck(cfg, data, model=script_model)
    (workdir / "factcheck.md").write_text(
        "# Fact check: %s\n\n%s\n" % (data.get("title", ""), "\n".join(report)), encoding="utf-8")
    log("kept %d shots after the fact-check" % len(data["shots"]))
    if len(data["shots"]) < 4:
        raise RuntimeError("only %d shots survived the fact-check; nothing published" % len(data["shots"]))

    log("images")
    shots = []
    subject = [w.strip(",:;.?!'\"()").lower()
               for w in (topic.get("title_en") or "").split()
               if len(w) > 3 and w.lower() not in STOP]
    pins = topic.get("pinned_images") or []
    for i, shot in enumerate(data["shots"], start=1):
        img = None
        for pin in pins:
            want = (pin.get("match") or "").lower()
            if want and want in (shot.get("narration") or "").lower():
                img = images.fetch_exact(pin["file"], workdir / ("shot%02d.jpg" % i))
                if img:
                    log("shot %d image pinned to %s" % (i, pin["file"]))
                break
        if img is None:
            img = images.fetch(shot["image_query"], workdir / ("shot%02d.jpg" % i), subject=subject)
        for clip in (topic.get("clips") or []):
            want = (clip.get("match") or "").lower()
            if want and want in (shot.get("narration") or "").lower():
                path = Path(clip["file"])
                if path.exists():
                    shot["clip"] = {"path": str(path), "file": clip["file"]}
                    shot["clip_seconds"] = float(clip.get("seconds") or 0.0)
                    shot["clip_start"] = float(clip.get("start") or 0.0)
                    log("shot %d gets clip %s" % (i, clip["file"]))
                else:
                    log("clip %s is missing, shot %d stays a still" % (clip["file"], i))
                break
        if not img:
            log("no image for %r, shot dropped" % shot["image_query"])
            continue
        shot["image"] = img
        shots.append(shot)
    if len(shots) < 4:
        raise RuntimeError("only %d shots have images; nothing published" % len(shots))

    log("narration")
    wavs = []
    gap = render.silence(workdir / "gap.wav", 0.3)
    for i, shot in enumerate(shots, start=1):
        wav = workdir / ("shot%02d.wav" % i)
        if wav.exists() and render.duration(wav) > 0.5:
            log("shot %d narration already made, reusing it" % i)
        else:
            audio, kind = narrator.speak(shot["narration"], voice, tts_model)
            # Write to a temporary name and rename, so a run that is killed mid-write
            # cannot leave a half-written wav that a later run would reuse.
            part = wav.with_suffix(".part.wav")
            render.audio_to_wav(audio, kind, part)
            part.replace(wav)
            if kind == "pcm" and i < len(shots):
                time.sleep(21)  # the fallback engine allows three requests a minute
        shot["wav"] = wav
        shot["seconds"] = render.duration(wav)
        wavs += [wav, gap]

    log("assembly")
    videos = []
    for i, shot in enumerate(shots, start=1):
        credit = images.credit_line(shot["image"], cfg["images"]["credit_format"] if "images" in cfg
                                    else "{artist} / Wikimedia Commons / {licence}")
        out = workdir / ("shot%02d.mp4" % i)
        clip = shot.get("clip")
        render.shot_video(shot["image"]["path"], shot["seconds"] + 0.35, out,
                          shot.get("onscreen", ""), credit, cfg["format"], cfg.get("onscreen", {}),
                          opening_title=data.get("title", "") if i == 1 else None,
                          clip=Path(clip["path"]) if clip else None,
                          clip_seconds=float(shot.get("clip_seconds") or 0.0),
                          clip_start=float(shot.get("clip_start") or 0.0))
        videos.append(out)
    silent = render.concat(videos, workdir / "video.mp4")
    narration = render.concat(wavs, workdir / "narration.wav")
    final = render.mux(silent, narration, workdir / "final.mp4", fps=cfg["format"].get("fps", 24))
    seconds = render.duration(final)
    size = final.stat().st_size
    log("built %s (%.1fs, %.1f MB)" % (final, seconds, size / 1e6))
    limit = cfg["upload"].get("max_upload_bytes", 26214400)
    if size > limit:
        raise RuntimeError("final file is %.1f MB, over the %d byte limit" % (size / 1e6, limit))

    # The description lists what the video actually shows, so a shot dropped for
    # want of an image must not leave its caption behind in the scene list.
    data["shots"] = shots
    credits = [images.credit_line(s["image"]) for s in shots]
    data["sources_used"] = sorted({c.get("source_url") for s in shots
                                   for c in (s.get("claims") or []) if c.get("source_url")})
    description = build_description(cfg, data, credits)

    audit = ["# Sources and images: %s" % data.get("title", ""), ""]
    for i, shot in enumerate(shots, start=1):
        audit.append("## shot %d" % i)
        audit.append("- narration: %s" % shot.get("narration", ""))
        audit.append("- image: %s" % shot["image"].get("title", ""))
        audit.append("- image page: %s" % shot["image"].get("page", ""))
        audit.append("- credit: %s" % images.credit_line(shot["image"]))
        for c in shot.get("claims") or []:
            audit.append("- claim: %s" % c.get("statement", ""))
            audit.append("  source: %s" % c.get("source_url", ""))
        audit.append("")
    (workdir / "sources.md").write_text("\n".join(audit), encoding="utf-8")
    (workdir / "title.txt").write_text(data.get("title", ""), encoding="utf-8")
    (workdir / "topic_id.txt").write_text(topic.get("id") or "", encoding="utf-8")
    # A video built on generated footage has to carry YouTube's altered or
    # synthetic content disclosure on the upload. The marker travels with the
    # artifact so the publish run knows without being told again.
    used_clips = [s for s in shots if s.get("clip")]
    (workdir / "synthetic.txt").write_text("yes" if used_clips else "no", encoding="utf-8")
    (workdir / "description.txt").write_text(description, encoding="utf-8")
    (workdir / "script_en.txt").write_text(
        "\n\n".join(s.get("narration", "") for s in shots), encoding="utf-8")
    # The opening line is the one thing worth reading before a video goes out.
    log("first line: %s" % (shots[0].get("narration", "") if shots else ""))
    try:
        ar = script.translate_ar(data, model=script_model)
        (workdir / "script_ar.txt").write_text("\n\n".join(ar), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log("arabic translation failed: %s" % exc)

    result = {"title": data.get("title", ""), "file": str(final), "description": description,
              "shots": len(shots), "seconds": seconds, "bytes": size}
    if dry_run:
        log("dry run: not uploading")
        return result

    result.update(upload_final(cfg, final, data["title"], description,
                               tags=tags_for(cfg, topic, data),
                               topic_id=topic.get("id"),
                               synthetic=bool(used_clips)))
    return result


def upload_final(cfg, final, title, description, tags=None, topic_id=None, synthetic=False):
    """Put a finished video on the channel and prove it is public from outside."""
    log("upload")
    creds = {"client_id": config.env("YT_CLIENT_ID"),
             "client_secret": config.env("YT_CLIENT_SECRET"),
             "refresh_token": config.env("YT_REFRESH_TOKEN")}
    tags = tags or cfg.get("upload", {}).get("tags") or ["ancient egypt", "history", "shorts"]
    res = youtube.upload(final, title, description, tags, CATEGORY_EDUCATION,
                         cfg["upload"].get("visibility", "public"), creds,
                         synthetic=synthetic)
    vid = res["id"]
    log("uploaded %s" % vid)
    # Both written before the checks that can fail. A run that dies while
    # verifying must not come back and upload the same message a second time.
    quota.record(vid)
    pend = _pending()
    if pend.get("requested_at"):
        pend["video_id"] = vid
        pend["topic_id"] = topic_id or pend.get("topic_id") or ""
        _save_pending(pend)
    # The altered or synthetic content disclosure belongs to the upload, not to
    # the picture drawn in the frame. YouTube echoes it in the write response and
    # does not return it from videos.list, so that echo is the proof it is on
    # this exact video. If it is missing, put it on the video directly; if it
    # still will not stick, take the video private rather than leave a realistic
    # generated scene on the channel undeclared.
    disclosed = False
    if synthetic:
        echo = res.get("status") or {}
        log("insert echoed status fields: %s" % (", ".join(sorted(echo)) or "none"))
        wanted_privacy = cfg["upload"].get("visibility", "public")
        if echo.get("containsSyntheticMedia") is not True:
            log("the insert response did not echo the disclosure; setting it on %s directly" % vid)
            # A status update rewrites the whole status, so privacy and the
            # made-for-kids answer go back in explicitly. Without them the video
            # would come back private and the publish would fail quietly.
            echo = youtube.set_status(
                vid, echo, creds,
                privacyStatus=echo.get("privacyStatus") or wanted_privacy,
                selfDeclaredMadeForKids=echo.get("selfDeclaredMadeForKids", False),
                containsSyntheticMedia=True)
        if echo.get("containsSyntheticMedia") is not True:
            log("the disclosure will not stick; taking %s back to private" % vid)
            youtube.set_status(vid, echo, creds, privacyStatus="private")
            raise RuntimeError("uploaded %s without the synthetic-media disclosure, so it was set "
                               "back to private and is not public" % vid)
        disclosed = True
        log("synthetic-media disclosure on %s: containsSyntheticMedia=true, privacyStatus=%s"
            % (vid, echo.get("privacyStatus") or "unchanged"))
        if echo.get("privacyStatus") not in (None, wanted_privacy):
            raise RuntimeError("uploaded %s with the disclosure but privacy is %s, not %s"
                               % (vid, echo.get("privacyStatus"), wanted_privacy))
    else:
        log("no generated footage in this cut: no synthetic-media disclosure")
    api_public, st = youtube.wait_public(vid, config.env("YOUTUBE_API_KEY", required=False))
    ok, info = youtube.outside_check(vid, title)
    if not ok:
        raise RuntimeError("uploaded %s but the outside check failed (%s)" % (vid, info))
    return {"video_id": vid, "api_public": api_public, "outside_ok": ok,
            "outside": info, "status": st, "synthetic_disclosure": disclosed}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--poll", action="store_true")
    ap.add_argument("--claim", action="store_true")
    ap.add_argument("--retry", action="store_true")
    ap.add_argument("--produce", nargs="?", const="", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--upload-dir", default=None,
                    help="publish an already built video from this directory")
    args = ap.parse_args(argv)

    cfg = config.series()
    word = cfg["trigger"]["word"]
    token = config.env("TELEGRAM_BOT_TOKEN", required=False)
    chat_id = config.env("TELEGRAM_CHAT_ID", required=False)

    if args.upload_dir:
        cfg = config.series()
        d = Path(args.upload_dir)
        log("publishing the video in %s" % d)
        require_room()
        # The topic stayed queued while the video waited for a look, so close it out
        # here or the next run would make the same video again.
        tid = (d / "topic_id.txt")
        tid = tid.read_text(encoding="utf-8").strip() if tid.exists() else ""
        # The marker the build wrote, or an explicit answer for a video built
        # before the marker existed. Guessing "no" here would publish generated
        # footage without the disclosure, so an unset answer is logged loudly.
        syn = (d / "synthetic.txt")
        syn = syn.read_text(encoding="utf-8").strip().lower() if syn.exists() else ""
        if not syn:
            syn = (os.environ.get("SYNTHETIC") or "").strip().lower()
        synthetic = syn in ("yes", "true", "1")
        if not syn:
            log("WARNING: no synthetic.txt in the artifact and SYNTHETIC is unset; "
                "publishing without the altered-content disclosure")
        else:
            log("altered-content disclosure: %s" % ("yes" if synthetic else "no"))
        res = upload_final(cfg, d / "final.mp4",
                           (d / "title.txt").read_text(encoding="utf-8").strip(),
                           (d / "description.txt").read_text(encoding="utf-8"),
                           topic_id=tid, synthetic=synthetic)
        mark_published(tid, res["video_id"])
        log("live at https://www.youtube.com/watch?v=%s" % res["video_id"])
        return 0

    pending = _pending()

    if args.poll or args.claim:
        if not (token and chat_id):
            raise SystemExit("missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID")
        if args.claim and pending.get("requested_at"):
            # One request at a time. His newer message waits its turn instead of
            # starting a second video, and this fire retries the one in hand.
            log("holding the request from %s, retrying it" % pending["requested_at"])
            return 0
        st = state.load("telegram", {"offset": None})
        offset, found = telegram.wait_for_trigger(token, chat_id, word, offset=st.get("offset"))
        state.save("telegram", {"offset": offset})
        if not found:
            log("no trigger")
            return 0
        override = found.replace(word, "", 1).strip() or None
        if args.claim:
            # The offset and the request are written in the same step, so a later
            # fire retries this request rather than losing it or reading the same
            # message twice.
            _save_pending({"topic": override or "",
                           "requested_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                           "attempts": 0})
            telegram.send(token, chat_id, msg(cfg, "started"))
            log("claimed: %s" % (override or "the next topic"))
            return 0
        telegram.send(token, chat_id, msg(cfg, "started"))
        args.produce = override if override else ""

    if args.retry:
        if not pending.get("requested_at"):
            log("nothing pending")
            return 0
        if pending.get("video_id"):
            # The last fire uploaded it and then died before it could say so.
            # One message must never become two videos: report this one and close.
            vid = pending["video_id"]
            log("already uploaded as %s on an earlier fire, not uploading again" % vid)
            ok, info = youtube.outside_check(vid, "")
            if not ok:
                log("it is still not visible from outside (%s); leaving the request open" % info)
                return 1
            mark_published(pending.get("topic_id") or "", vid)
            _save_pending({})
            if token and chat_id:
                telegram.send(token, chat_id, msg(
                    cfg, "live", url="https://www.youtube.com/shorts/%s" % vid, title=""))
            return 0
        args.produce = pending.get("topic") or ""
        log("retrying the request from %s, attempt %d"
            % (pending["requested_at"], int(pending.get("attempts") or 0) + 1))

    if args.produce is None:
        log("nothing to do")
        return 0

    if not args.dry_run:
        require_room()

    data = config.topics()
    result = None
    # A topic whose sources cannot support four verified shots is dropped and the
    # next one in the queue is tried, rather than publishing a thin video or
    # stopping the whole night on one weak topic.
    for attempt in range(1, 4):
        topic = pick_topic(data, args.produce or None)
        if not topic:
            if token and chat_id:
                telegram.send(token, chat_id, msg(cfg, "empty"))
            return 0
        try:
            result = produce(cfg, topic, config.WORK, dry_run=args.dry_run)
            break
        except Exception as exc:  # noqa: BLE001
            thin = "survived the fact-check" in str(exc)
            quota = "daily quota reached" in str(exc)
            if thin and not args.produce and attempt < 3:
                log("topic %s cannot support four verified shots, trying the next"
                    % topic.get("id"))
                for t in data.get("topics", []):
                    if t.get("id") == topic.get("id"):
                        t["used"] = True
                        t["status"] = "skipped_thin"
                data["next_id"] = next((t["id"] for t in data["topics"]
                                        if not t.get("used")
                                        and t.get("status") == "queued"), None)
                config.save_topics(data)
                continue
            log("failed: %s" % exc)
            if quota:
                # It cannot succeed again today, so retrying would only burn fires.
                if token and chat_id:
                    telegram.send(token, chat_id, msg(cfg, "quota"))
                _save_pending({})
                return 0
            pend = _pending()
            if pend.get("requested_at") and not thin:
                pend["attempts"] = int(pend.get("attempts") or 0) + 1
                pend["last_error"] = str(exc)[:300]
                if pend["attempts"] < MAX_ATTEMPTS:
                    _save_pending(pend)
                    log("kept for the next fire, attempt %d of %d"
                        % (pend["attempts"], MAX_ATTEMPTS))
                    return 0
                log("giving up after %d attempts" % pend["attempts"])
            _save_pending({})
            if token and chat_id:
                telegram.send(token, chat_id, msg(cfg, "failed_thin" if thin else "failed"))
            return 0
    if result is None:
        return 1

    if not args.dry_run and result.get("video_id"):
        for t in data.get("topics", []):
            if t.get("id") == topic.get("id"):
                t["used"] = True
                t["status"] = "published"
                t["video_id"] = result["video_id"]
                t["published_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        nxt = next((t["id"] for t in data.get("topics", []) if not t.get("used")), None)
        data["next_id"] = nxt
        config.save_topics(data)
        _save_pending({})
        if token and chat_id:
            telegram.send(token, chat_id, msg(
                cfg, "live",
                url="https://www.youtube.com/shorts/%s" % result["video_id"],
                title=result.get("title", "")))
    print(json.dumps({k: v for k, v in result.items() if k != "description"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
