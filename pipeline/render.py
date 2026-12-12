"""ffmpeg assembly: 1080x1920, slow push on a real photograph, one caption cue, credit block, narration."""
import re
import subprocess
import unicodedata
import wave
from pathlib import Path


def overlay_text(text):
    """Text the overlay font can actually draw.

    Wikimedia attribution and model-written titles arrive with non-breaking and
    narrow spaces. DejaVu Sans has no glyph for those, so they render as an empty
    box in the middle of the caption: on 12 December the title read
    "Building the Great[]Pyramid of Giza" on screen. Everything here is normalised
    to a plain space, and anything the font has no coverage for is dropped rather
    than shown as a box.
    """
    s = unicodedata.normalize("NFKC", text or "")
    # Every space-like and every invisible formatting character becomes a space,
    # including the directional marks (U+200E/U+200F) and the bidi controls that
    # an attribution string can carry invisibly. DejaVu draws each of those as an
    # empty box, which is how one appeared after "Wikimedia Commons /" on the
    # mortar credit on 12 December even though the text read as clean ASCII.
    s = re.sub("[\u00a0\u1680\u2000-\u200f\u202a-\u202e\u202f\u205f"
               "\u2060-\u206f\u3000\ufeff]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    for a, b in (("\u2013", "-"), ("\u2014", "-"), ("\u2018", "'"), ("\u2019", "'"),
                 ("\u201c", '"'), ("\u201d", '"'), ("\u2026", "...")):
        s = s.replace(a, b)
    # Printable ASCII plus Latin-1: DejaVu covers accented letters, and dropping
    # them turned the photographer "Jorge Lascar" into "Jorge Lscar" on screen.
    # Anything else is a character this font may not have.
    return "".join(ch for ch in s if 32 <= ord(ch) <= 126 or 160 <= ord(ch) <= 255)



def wrap_lines(text, width, max_lines=3):
    """Split text into short lines. Returns a list, never a string with newlines."""
    words, lines, line = overlay_text(text).split(), [], ""
    for word in words:
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    if line:
        lines.append(line)
    return lines[:max_lines] or [" "]


def _draw_lines(prefix, lines, font, size, x_expr, y_first, line_height, colour="0xD8D8D8",
                box_alpha=0.72, alpha="if(lt(t,0.3),t/0.3,1)", enable=None):
    """One drawtext per line, stacked downward from y_first."""
    parts = []
    for i, line in enumerate(lines):
        f = Path(prefix + (".%d" % i) + ".txt")
        f.write_text(line, encoding="utf-8")
        parts.append(
            "drawtext=textfile='%s':fontfile='%s':fontsize=%d:fontcolor=%s:"
            "box=1:boxcolor=black@%s:boxborderw=14:line_spacing=6:x=%s:y=%s:alpha='%s'%s"
            % (f, font, size, colour, box_alpha, x_expr,
               ("%d+%d*%d" % (y_first, i, line_height)) if i else str(y_first), alpha,
               (":enable='%s'" % enable) if enable else ""))
    return parts


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s\n%s" % (" ".join(cmd), p.stderr[-3000:]))
    return p.stdout


def pcm_to_wav(pcm, wav_path, rate=24000):
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return wav_path


def audio_to_wav(data, kind, wav_path, rate=24000):
    """Turn whatever the narration engine returned into the wav the assembly wants."""
    if kind == "pcm":
        return pcm_to_wav(data, wav_path, rate)
    src = Path(str(wav_path) + ".src")
    src.write_bytes(data)
    try:
        _run(["ffmpeg", "-y", "-i", str(src), "-ac", "1", "-ar", str(rate),
              "-f", "wav", str(wav_path)])
    finally:
        src.unlink(missing_ok=True)
    return wav_path


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True)
    return float(out.stdout.strip() or 0)


def silence(path, seconds=0.3, rate=24000):
    _run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=%d:cl=mono" % rate,
          "-t", str(seconds), str(path)])
    return path


def shot_video(image, seconds, out_path, caption, credit, fmt, onscreen_cfg,
               opening_title=None, clip=None, clip_seconds=0.0, clip_start=0.0, anchor="center"):
    """One shot: a still, a generated clip, or a clip that hands over to a still.

    A clip is never stretched to fill its shot. Played slower than about 0.95x a
    landscape push-in reads as a broken video, so a clip shorter than its shot
    plays at normal speed and the shot's own still carries the remainder. The
    caption is drawn once over the joined timeline, so it does not fade twice.
    """
    fps = fmt.get("fps", 24)
    w, h = fmt.get("width", 1080), fmt.get("height", 1920)
    font = onscreen_cfg.get("font", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    cap = Path(str(out_path) + ".cap.txt")
    cap.write_text((overlay_text(caption)[:34] or " "), encoding="utf-8")
    cred = Path(str(out_path) + ".cred.txt")
    lines = wrap_lines(credit, 46, 3) or ["Wikimedia Commons"]
    cred.write_text(" ".join(lines), encoding="utf-8")
    cred_size = 25 if max((len(x) for x in lines), default=0) <= 50 else 21
    clip_lines = wrap_lines(onscreen_cfg.get("clip_credit", "AI-generated footage (Google Flow)"),
                            46, 2)
    clip_credit_size = 25 if max((len(x) for x in clip_lines), default=0) <= 50 else 21
    margin = 430
    # A landscape photograph cropped to a portrait frame loses its sides; where
    # the subject sits high in the frame (pyramids against sky) the crop has to
    # move up with it or the apex is cut off.
    crop_y = {"top": "(ih-oh)*0.12", "bottom": "(ih-oh)*0.88"}.get(anchor, "(ih-oh)/2")
    base = (
        "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d:(iw-ow)/2:%s,"
        "zoompan=z='min(1+0.0009*on,1.10)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=%dx%d:fps=%d"
    ) % (w, h, w, h, crop_y, w, h, fps)
    overlay = []          # caption, and the title card on shot 1
    credit_parts = None   # callable: build the credit drawtexts for a time window
    if onscreen_cfg.get("layout", "classic") == "band":
        overlay.append(
            "drawtext=textfile='%s':fontfile='%s':fontsize=52:fontcolor=white:"
            "box=1:boxcolor=black@0.72:boxborderw=18:line_spacing=6:x=(w-text_w)/2:y=168:"
            "alpha='if(lt(t,0.3),t/0.3,1)'" % (cap, font))

        def credit_parts(enable=None):
            return _draw_lines(str(out_path) + ".cred", lines, font, cred_size,
                               "44", 1590, 34, enable=enable)

        def clip_credit_parts(enable=None):
            return _draw_lines(str(out_path) + ".clipcred", clip_lines, font, clip_credit_size,
                               "44", 1590, 34, enable=enable)

        if opening_title:
            tlines = wrap_lines(opening_title, 18, 4)
            top = int(h / 2 - len(tlines) * 40)
            overlay += _draw_lines(str(out_path) + ".title", tlines, font, 64,
                                   "(w-text_w)/2", top, 80, colour="white", box_alpha=0.78,
                                   alpha="if(lt(t,0.35),t/0.35,if(lt(t,1.35),1,if(lt(t,1.7),(1.7-t)/0.35,0)))")
    else:
        overlay.append(
            "drawtext=textfile='%s':fontfile='%s':fontsize=58:fontcolor=white:borderw=4:bordercolor=black:"
            "shadowx=2:shadowy=2:shadowcolor=black@0.5:x=(w-text_w)/2:y=h-%d-text_h:"
            "alpha='if(lt(t,0.4),t/0.4,1)'" % (cap, font, margin))

        def credit_parts(enable=None):
            return _draw_lines(str(out_path) + ".cred", lines, font, cred_size,
                               "40", 118, 34, box_alpha=0.6, alpha="if(lt(t,0.4),t/0.4,1)",
                               enable=enable)

        def clip_credit_parts(enable=None):
            return _draw_lines(str(out_path) + ".clipcred", clip_lines, font, clip_credit_size,
                               "40", 118, 34, box_alpha=0.6, alpha="if(lt(t,0.4),t/0.4,1)",
                               enable=enable)

    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
           "-pix_fmt", "yuv420p", "-r", str(fps), "-an", str(out_path)]

    if clip:
        have = duration(clip) or 0.0
        begin = max(float(clip_start or 0.0), 0.0)
        left = max(have - begin, 0.0) if have else seconds
        want = float(clip_seconds or left or seconds)
        play = min(want, left, seconds)
        rest = seconds - play
        # begin trims the head of the clip: a rutted track in its first seconds
        # made a Bronze Age quarry read as a working quarry today.
        clip_f = ("trim=%.3f:%.3f,setpts=PTS-STARTPTS,scale=%d:%d:force_original_aspect_ratio=increase,"
                  "crop=%d:%d,setsar=1,fps=%d" % (begin, begin + play, w, h, w, h, fps))
        # Generated footage is not a Wikimedia photograph. Its own credit runs
        # while it is on screen, and the photograph's credit takes over at the cut.
        if rest <= 0.25:
            chain = ",".join(overlay + clip_credit_parts())
            _run(["ffmpeg", "-y", "-i", str(clip), "-t", "%.2f" % seconds,
                  "-vf", clip_f + "," + chain] + enc)
            return out_path
        chain = ",".join(overlay + clip_credit_parts("lt(t,%.3f)" % play)
                         + credit_parts("gte(t,%.3f)" % play))
        still_f = (base + ",trim=0:%.3f,setpts=PTS-STARTPTS" % rest)
        _run(["ffmpeg", "-y", "-i", str(clip), "-loop", "1", "-framerate", str(fps),
              "-i", str(image), "-t", "%.2f" % seconds,
              "-filter_complex",
              "[0:v]%s[v0];[1:v]%s[v1];[v0][v1]concat=n=2:v=1:a=0[vc];[vc]%s[vout]"
              % (clip_f, still_f, chain),
              "-map", "[vout]"] + enc)
        return out_path

    chain = ",".join(overlay + credit_parts())
    _run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(fps), "-i", str(image),
          "-t", "%.2f" % seconds, "-vf", base + "," + chain] + enc)
    return out_path


def concat(paths, out_path):
    listfile = Path(str(out_path) + ".list")
    listfile.write_text("".join("file '%s'\n" % p for p in paths), encoding="utf-8")
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listfile),
          "-c", "copy", str(out_path)])
    return out_path


def mux(video, audio, out_path, fps=24, gain_db=-1.5):
    _run(["ffmpeg", "-y", "-i", str(video), "-i", str(audio),
          "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,volume=%.1fdB" % gain_db,
          "-c:v", "libx264", "-preset", "veryfast", "-b:v", "2400k",
          "-maxrate", "3000k", "-bufsize", "6000k", "-pix_fmt", "yuv420p", "-r", str(fps),
          "-c:a", "aac", "-b:a", "128k", "-ac", "1", "-ar", "48000",
          "-shortest", "-movflags", "+faststart", str(out_path)])
    return out_path
