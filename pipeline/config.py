import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERIES_PATH = ROOT / "series" / "untold_egypt.json"
TOPICS_PATH = ROOT / "series" / "topics.json"
STATE_DIR = ROOT / "state"
WORK = Path(os.environ.get("WORK_DIR", "/tmp/untold"))


def series():
    return json.loads(SERIES_PATH.read_text(encoding="utf-8"))


def topics():
    return json.loads(TOPICS_PATH.read_text(encoding="utf-8"))


def save_topics(data):
    TOPICS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def env(name, required=True, default=None):
    """Secrets are pasted by hand, so a stray newline or space is common. Strip it."""
    v = (os.environ.get(name, default) or "").strip() or None
    if required and not v:
        raise SystemExit(f"missing environment variable {name}")
    return v
