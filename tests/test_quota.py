"""The upload allowance guard.

No network: the ledger is a temp state directory and the clock is passed in.
YouTube gives no number to count against, so the count is ours, and a spent day
must stop a run before it builds a video it cannot upload.
"""
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from pipeline import config, quota, run, state  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
config.STATE_DIR = TMP / "state"
state.STATE_DIR = config.STATE_DIR
config.STATE_DIR.mkdir(parents=True, exist_ok=True)

NOW = time.time()
FAILS = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


# an empty ledger has the whole allowance
check("an empty ledger is empty", quota.recent(NOW) == [])
check("an empty ledger has room", quota.room(NOW) == quota.CAP)

# ten uploads in the last day fill it
for i in range(quota.CAP):
    quota.record("VID%09d" % i, when=NOW - 3600)
check("ten uploads count", len(quota.recent(NOW)) == quota.CAP)
check("no room at ten", quota.room(NOW) == 0)

try:
    run.require_room()
    check("require_room refuses a spent day", False)
except SystemExit as exc:
    check("require_room refuses a spent day", "upload cap" in str(exc))
except Exception as exc:  # noqa: BLE001
    check("require_room refuses a spent day (%r)" % exc, False)

# one of them is a day old, so the window has room again
quota.record("OLD00000001", when=NOW - 25 * 3600)
check("an upload older than a day stops counting", len(quota.recent(NOW)) == quota.CAP)
check("expiry is the oldest upload plus a day",
      abs(quota.oldest_expiry(NOW) - (NOW - 3600 + quota.WINDOW)) < 2)

# and with nine recent, the guard lets the next one through
state.save(quota.NAME, {"uploads": [
    {"video_id": "V%d" % i, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 7200))}
    for i in range(quota.CAP - 1)]})
try:
    run.require_room()
    check("require_room allows the tenth", True)
except SystemExit:
    check("require_room allows the tenth", False)

# a garbled entry is ignored rather than crashing the run
state.save(quota.NAME, {"uploads": [{"video_id": "X", "at": "not a date"}]})
check("a garbled entry is skipped", quota.recent(NOW) == [])

print("all checks passed" if not FAILS else "FAILED: %s" % ", ".join(FAILS))
sys.exit(1 if FAILS else 0)
