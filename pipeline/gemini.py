"""Gemini text, grounded verification and TTS. Free tier: text 500 req/day, TTS 10 req/day."""
import base64
import json
import os
import re
import time

import requests

BASE = "https://generativelanguage.googleapis.com/v1beta"


def loads(raw):
    """Parse the model's JSON.

    The model occasionally wraps the object in a code fence or leaves a trailing
    comma before a closing brace. Both are repaired here rather than failing a
    whole video over punctuation.
    """
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text[3:]
        if text.lstrip().lower().startswith("json"):
            text = text.lstrip()[4:]
        text = text.split("```")[0]
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        body = re.sub(r",(\s*[}\]])", r"\1", text[start:end + 1])
        return json.loads(body)


def _key():
    k = os.environ.get("GEMINI_API_KEY")
    if not k:
        raise SystemExit("missing environment variable GEMINI_API_KEY")
    return k


def _post(model, body, timeout=240, attempts=4):
    last = None
    for i in range(attempts):
        r = requests.post(
            f"{BASE}/models/{model}:generateContent",
            headers={"x-goog-api-key": _key(), "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
        if r.status_code == 200:
            return r.json()
        last = f"{r.status_code} {r.text[:400]}"
        # A daily quota will not refill for hours, so retrying only burns the
        # run's whole budget. Fail at once and let the caller tell him.
        if r.status_code == 429 and re.search(r"per day|per_day|PerDay", r.text, re.I):
            raise RuntimeError(f"daily quota reached for {model}: {r.text[:200]}")
        # 429 = per-minute limit on the free tier; back off and retry.
        if r.status_code in (429, 500, 503):
            time.sleep(20 * (i + 1))
            continue
        break
    raise RuntimeError(f"gemini call failed: {last}")


def text(prompt, model="gemini-2.5-flash", system=None, temperature=0.5,
         json_mode=False, grounding=False, timeout=240):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    cfg = {"temperature": temperature}
    if json_mode:
        cfg["responseMimeType"] = "application/json"
    body["generationConfig"] = cfg
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if grounding:
        body["tools"] = [{"google_search": {}}]
    data = _post(model, body, timeout=timeout)
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    out = "".join(p.get("text", "") for p in parts)
    uris = []
    for chunk in (cand.get("groundingMetadata") or {}).get("groundingChunks") or []:
        web = chunk.get("web") or {}
        if web.get("uri"):
            uris.append({"uri": web["uri"], "title": web.get("title", "")})
    return out, uris


def tts(speech, voice, model="gemini-2.5-flash-preview-tts", attempts=3):
    """Return raw PCM s16le mono 24 kHz bytes."""
    body = {
        "contents": [{"parts": [{"text": speech}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    last = None
    for i in range(attempts):
        try:
            data = _post(model, body, timeout=300)
            part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
            return base64.b64decode(part["data"])
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(25 * (i + 1))
    raise RuntimeError(f"tts failed: {last}")
