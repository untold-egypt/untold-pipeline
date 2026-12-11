import json

from .config import STATE_DIR


def _path(name):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / (name + ".json")


def load(name, default=None):
    p = _path(name)
    if not p.exists():
        return default if default is not None else {}
    return json.loads(p.read_text(encoding="utf-8"))


def save(name, data):
    _path(name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
