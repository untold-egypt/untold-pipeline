"""The channel's own upload allowance, counted before anything is built.

YouTube refuses the upload after a burst with uploadLimitExceeded, "The user has
exceeded the number of videos they may upload". On 11 December 2026 ten uploads
went through and the eleventh was refused, twice, including once after midnight
Pacific: it is a rolling window, not a midnight reset. The only dependable guard
is our own ledger, written the moment an upload gets an id and read before the
next one starts, because the API gives no number to count against.
"""
import calendar
import time

from . import state

CAP = 10                      # measured on 11 December 2026: ten through, the eleventh refused
WINDOW = 24 * 3600
NAME = "published_log"


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _epoch(stamp):
    return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))


def entries():
    return list((state.load(NAME, {"uploads": []}) or {}).get("uploads") or [])


def record(video_id, when=None):
    """Call the moment YouTube returns an id, before any check that can fail."""
    data = state.load(NAME, {"uploads": []}) or {"uploads": []}
    ups = list(data.get("uploads") or [])
    ups.append({"video_id": video_id, "at": _iso(when if when is not None else time.time())})
    data["uploads"] = ups[-200:]
    state.save(NAME, data)


def recent(now=None):
    now = now if now is not None else time.time()
    out = []
    for entry in entries():
        try:
            if now - _epoch(entry["at"]) < WINDOW:
                out.append(entry)
        except (KeyError, ValueError, TypeError):
            continue
    return out


def room(now=None):
    return max(0, CAP - len(recent(now)))


def oldest_expiry(now=None):
    """When the oldest upload in the window stops counting."""
    now = now if now is not None else time.time()
    stamps = []
    for entry in recent(now):
        try:
            stamps.append(_epoch(entry["at"]))
        except (KeyError, ValueError, TypeError):
            continue
    return (min(stamps) + WINDOW) if stamps else None
