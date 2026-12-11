"""One entry point. Poll the trigger, produce one Short, publish it, prove it is live."""
import argparse
import json
import sys
import time
from pathlib import Path

from . import config, gemini, images, render, script, state, telegram, youtube

CATEGORY_EDUCATION = "27"


def msg(cfg, key, **kw):
    """Every word the bot says to him is Egyptian Arabic, from the series config."""
    table = cfg.get("messages_ar") or {}
    text = table.get(key) or {"started": "بدأت.", "empty": "مفيش حاجة اتنشرت.",
                              "failed": "وقفت: {error}", "live": "{url}"}[key]
    return text.format(**kw)


def log(msg):
    print("[untold] " + msg, flush=True)


def pick_topic(data, override=None):
    topics = data.get("topics", [])
    if override:
        return {"id": "ADHOC", "title_en": override, "angle": override,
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
    return cfg["description_template"].format(
        hook_paragraph=data.get("hook_paragraph", data.get("summary", "")),
        sources="\n".join("- " + s for s in data.get("sources_used", [])) or "- see images",
        image_credits="; ".join(credits) or "none",
    )


def produce(cfg, topic, workdir, dry_run=False):
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    pipe = cfg.get("pipeline", {})
    voice = cfg["narration"]["voice"]
    tts_model = pipe.get("tts_model", "gemini-2.5-flash-preview-tts")
    script_model = pipe.get("script_model", "gemini-3.5-flash-lite")

    log("script: %s" % (topic.get("title_en") or topic.get("title")))
    cache = workdir / "script.json"
    if cache.exists():
        # Resume after an interrupted run: the same script, so the narration already
        # generated for it still matches.
        data = json.loads(cache.read_text(encoding="utf-8"))
        log("reused the script from the interrupted run")
    else:
        data = script.generate(cfg, topic, model=script_model)
        cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    words = sum(len((s.get("narration") or "").split()) for s in data["shots"])
    log("%d shots, %d words" % (len(data["shots"]), words))
    if not data["shots"]:
        raise RuntimeError("the model returned no shots")
    if words > pipe.get("max_narration_words", 150) * 1.25:
        raise RuntimeError("script too long: %d words" % words)

    log("fact-check")
    data, report = script.factcheck(cfg, data, model=script_model)
    (workdir / "factcheck.md").write_text(
        "# Fact check: %s\n\n%s\n" % (data.get("title", ""), "\n".join(report)), encoding="utf-8")
    log("kept %d shots after the fact-check" % len(data["shots"]))
    if len(data["shots"]) < 4:
        raise RuntimeError("only %d shots survived the fact-check; nothing published" % len(data["shots"]))

    log("images")
    shots = []
    for i, shot in enumerate(data["shots"], start=1):
        img = images.fetch(shot["image_query"], workdir / ("shot%02d.jpg" % i))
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
            pcm = gemini.tts(shot["narration"], voice, tts_model)
            # Write to a temporary name and rename, so a run that is killed mid-write
            # cannot leave a half-written wav that a later run would reuse.
            part = wav.with_suffix(".part.wav")
            render.pcm_to_wav(pcm, part)
            part.replace(wav)
            if i < len(shots):
                time.sleep(21)  # free tier allows 3 TTS requests a minute
        shot["wav"] = wav
        shot["seconds"] = render.duration(wav)
        wavs += [wav, gap]

    log("assembly")
    videos = []
    for i, shot in enumerate(shots, start=1):
        credit = images.credit_line(shot["image"], cfg["images"]["credit_format"] if "images" in cfg
                                    else "{artist} / Wikimedia Commons / {licence}")
        out = workdir / ("shot%02d.mp4" % i)
        render.shot_video(shot["image"]["path"], shot["seconds"] + 0.35, out,
                          shot.get("onscreen", ""), credit, cfg["format"], cfg.get("onscreen", {}))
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
    (workdir / "description.txt").write_text(description, encoding="utf-8")
    (workdir / "script_en.txt").write_text(
        "\n\n".join(s.get("narration", "") for s in shots), encoding="utf-8")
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

    log("upload")
    creds = {"client_id": config.env("YT_CLIENT_ID"),
             "client_secret": config.env("YT_CLIENT_SECRET"),
             "refresh_token": config.env("YT_REFRESH_TOKEN")}
    tags = ["ancient egypt", "deir el medina", "history", "shorts"]
    res = youtube.upload(final, data["title"], description, tags, CATEGORY_EDUCATION,
                         cfg["upload"].get("visibility", "public"), creds)
    vid = res["id"]
    log("uploaded %s" % vid)
    api_public, st = youtube.wait_public(vid, config.env("YOUTUBE_API_KEY", required=False))
    ok, info = youtube.outside_check(vid, data["title"])
    result.update({"video_id": vid, "api_public": api_public, "outside_ok": ok,
                   "outside": info, "status": st})
    if not ok:
        raise RuntimeError("uploaded %s but the outside check failed (%s)" % (vid, info))
    return result


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--poll", action="store_true")
    ap.add_argument("--claim", action="store_true")
    ap.add_argument("--produce", nargs="?", const="", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    cfg = config.series()
    word = cfg["trigger"]["word"]
    token = config.env("TELEGRAM_BOT_TOKEN", required=False)
    chat_id = config.env("TELEGRAM_CHAT_ID", required=False)

    if args.poll or args.claim:
        if not (token and chat_id):
            raise SystemExit("missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID")
        st = state.load("telegram", {"offset": None})
        offset, found = telegram.wait_for_trigger(token, chat_id, word, offset=st.get("offset"))
        state.save("telegram", {"offset": offset})
        if not found:
            log("no trigger")
            return 0
        override = found.replace(word, "", 1).strip() or None
        telegram.send(token, chat_id, msg(cfg, "started"))
        if args.claim:
            # Hand the request to a later step through a file, so the offset is
            # committed before any video is started. A produce takes minutes and
            # the trigger keeps firing; without this the same message is read
            # again and the same video is built twice.
            config.WORK.mkdir(parents=True, exist_ok=True)
            (config.WORK / "claimed.json").write_text(
                json.dumps({"topic": override or ""}, ensure_ascii=False), encoding="utf-8")
            log("claimed: %s" % (override or "the next topic"))
            return 0
        args.produce = override if override else ""

    if args.produce is None:
        log("nothing to do")
        return 0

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
            if token and chat_id:
                key = "failed_thin" if thin else ("quota" if quota else "failed")
                telegram.send(token, chat_id, msg(cfg, key))
            if thin:
                return 0
            raise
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
