"""Narration.

The voice is Microsoft Edge's read-aloud engine through edge-tts: free, no API
key, no account and no per-day call limit, which is what the free Gemini
narration quota kept capping at ten calls a day.

That route is unofficial and can be blocked without warning, so every failure
falls back to the Gemini voice rather than losing the video. The caller is told
which engine answered, because the fallback is rate limited and has to be paced.
"""
import asyncio

from . import gemini

# A warm, conversational narrator rather than a newsreader, slowed a little:
# at the default speed this voice runs about 205 words a minute, which is
# newsreader pace and too fast to follow on a phone.
EDGE_VOICE = "en-US-AndrewNeural"
EDGE_RATE = "-12%"


def log(message):
    print("[untold] " + message, flush=True)


async def _edge(text, voice):
    import edge_tts

    communicate = edge_tts.Communicate(text, voice, rate=EDGE_RATE)
    buffer = bytearray()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            buffer += chunk["data"]
    return bytes(buffer)


def speak(text, gemini_voice=None, gemini_model=None, edge_voice=None):
    """Return (bytes, kind): kind is "mp3" from Edge, "pcm" from the fallback."""
    try:
        audio = asyncio.run(_edge(text, edge_voice or EDGE_VOICE))
        if len(audio) < 2000:
            raise RuntimeError("edge-tts returned %d bytes" % len(audio))
        return audio, "mp3"
    except Exception as exc:  # noqa: BLE001
        log("edge narration unavailable (%s), using the Gemini voice" % str(exc)[:160])
        return gemini.tts(text, gemini_voice, gemini_model), "pcm"
