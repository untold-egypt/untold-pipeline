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
    s = re.sub("[\u00a0\u1680\u2000-\u200b\u202f\u205f\u2060\u3000]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return "".join(ch for ch in s if ord(ch) < 0x2100)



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


def shot_video(image, seconds, out_path, caption, credit, fmt, onscreen_cfg, opening_title=None):
    fps = fmt.get("fps", 24)
    w, h = fmt.get("width", 1080), fmt.get("height", 1920)
    font = onscreen_cfg.get("font", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    cap = Path(str(out_path) + ".cap.txt")
    cap.write_text((overlay_text(caption)[:34] or " "), encoding="utf-8")
    cred = Path(str(out_path) + ".cred.txt")
    # Wrapped and shrunk so the credit stays inside the frame. On 11 December a
    # long credit ran off the right edge of the video, half of it unreadable.
    words, lines, line = overlay_text(credit).split(), [], ""
    for word in words:
        if line and len(line) + 1 + len(word) > 46:
            lines.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    if line:
        lines.append(line)
    credit_text = "\n".join(lines[:3]) or "Wikimedia Commons"
    cred.write_text(credit_text, encoding="utf-8")
    cred_size = 25 if max((len(x) for x in lines[:3]), default=0) <= 50 else 21
    margin = 430
    base = (
        "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
        "zoompan=z='min(1+0.0009*on,1.10)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=%dx%d:fps=%d"
    ) % (w, h, w, h, w, h, fps)
    if onscreen_cfg.get("layout", "classic") == "band":
        # A different look for the channel: caption high in a solid band, credit
        # low, and the video's own title over the first shot for its first 1.6 s.
        parts = [base,
                 "drawtext=textfile='%s':fontfile='%s':fontsize=52:fontcolor=white:"
                 "box=1:boxcolor=black@0.72:boxborderw=18:line_spacing=6:x=(w-text_w)/2:y=168:"
                 "alpha='if(lt(t,0.3),t/0.3,1)'" % (cap, font),
                 "drawtext=textfile='%s':fontfile='%s':fontsize=%d:fontcolor=0xD8D8D8:"
                 "box=1:boxcolor=black@0.72:boxborderw=14:line_spacing=6:x=44:y=h-330:"
                 "alpha='if(lt(t,0.3),t/0.3,1)'" % (cred, font, cred_size)]
        if opening_title:
            title_file = Path(str(out_path) + ".title.txt")
            words, lines, line = overlay_text(opening_title).split(), [], ""
            for word in words:
                if line and len(line) + 1 + len(word) > 18:
                    lines.append(line)
                    line = word
                else:
                    line = (line + " " + word).strip()
            if line:
                lines.append(line)
            title_file.write_text("\n".join(lines[:4]), encoding="utf-8")
            parts.append(
                "drawtext=textfile='%s':fontfile='%s':fontsize=64:fontcolor=white:"
                "box=1:boxcolor=black@0.78:boxborderw=26:line_spacing=10:"
                "x=(w-text_w)/2:y=(h-text_h)/2:"
                "alpha='if(lt(t,0.35),t/0.35,if(lt(t,1.35),1,if(lt(t,1.7),(1.7-t)/0.35,0)))'"
                % (title_file, font))
        vf = ",".join(parts)
    else:
        vf = base + (
            ",drawtext=textfile='%s':fontfile='%s':fontsize=58:fontcolor=white:borderw=4:bordercolor=black:"
            "shadowx=2:shadowy=2:shadowcolor=black@0.5:x=(w-text_w)/2:y=h-%d-text_h:"
            "alpha='if(lt(t,0.4),t/0.4,1)',"
            "drawtext=textfile='%s':fontfile='%s':fontsize=%d:fontcolor=0xD8D8D8:"
            "box=1:boxcolor=black@0.6:boxborderw=12:line_spacing=6:x=40:y=118:"
            "alpha='if(lt(t,0.4),t/0.4,1)'"
        ) % (cap, font, margin, cred, font, cred_size)
    if str(image).lower().endswith((".mp4", ".mov", ".m4v", ".webm")):
        # A generated clip instead of a photograph. It is scaled and cropped to
        # the frame like an image, then stretched to the shot's length with a
        # gentle slowdown rather than a freeze, which on a wide landscape shot
        # is invisible and keeps the camera moving to the last frame.
        length = duration(image) or seconds
        factor = max(length / seconds, 1.0)
        vf_video = ("setpts=%.4f*PTS,scale=%d:%d:force_original_aspect_ratio=increase,"
                    "crop=%d:%d,setsar=1," % (factor, w, h, w, h)) + vf.split(",", 1)[1] \
            if "," in vf else vf
        _run(["ffmpeg", "-y", "-i", str(image), "-t", "%.2f" % seconds, "-vf", vf_video, "-an",
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
              "-pix_fmt", "yuv420p", "-r", str(fps), str(out_path)])
        return out_path
    _run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(fps), "-i", str(image),
          "-t", "%.2f" % seconds, "-vf", vf, "-an",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
          "-pix_fmt", "yuv420p", "-r", str(fps), str(out_path)])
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
