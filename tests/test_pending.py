"""The one-message-one-video rule, and the promise that a claimed request is
never lost.

No network, no Telegram, no YouTube: the poll, the produce and the send are all
stubbed, and state lives in a temp directory.
"""
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from pipeline import config, run, state, telegram  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
config.STATE_DIR = TMP / "state"
state.STATE_DIR = config.STATE_DIR
config.STATE_DIR.mkdir(parents=True, exist_ok=True)
config.WORK = TMP / "work"

os.environ["TELEGRAM_BOT_TOKEN"] = "test-token"
os.environ["TELEGRAM_CHAT_ID"] = "2127606842"

SENT = []
WORLD = {"polls": 0, "message": "فيديو", "fails": 0, "error": "image fetch timed out"}


def fake_wait(token, chat_id, word, offset=None, poll_seconds=0):
    WORLD["polls"] += 1
    if WORLD["message"] is None:
        return offset, None
    return 1001, WORLD["message"]


def fake_send(token, chat_id, text):
    SENT.append(text)
    return {"message_id": len(SENT)}


def fake_produce(cfg, topic, work, dry_run=False):
    if WORLD["fails"] > 0:
        WORLD["fails"] -= 1
        raise RuntimeError(WORLD["error"])
    return {"video_id": "TEST0000001", "title": "a test video"}


telegram.wait_for_trigger = fake_wait
telegram.send = fake_send
run.produce = fake_produce
config.topics = lambda: {"next_id": "T99", "topics": [{"id": "T99", "status": "queued", "used": False}]}
config.save_topics = lambda data: None


def pending():
    return state.load("pending", {}) or {}


def reset(message="فيديو"):
    state.save("pending", {})
    state.save("telegram", {"offset": None})
    WORLD.update(polls=0, message=message, fails=0, error="image fetch timed out")
    SENT.clear()


def check(name, cond, detail=""):
    if not cond:
        raise SystemExit("FAIL %s %s" % (name, detail))
    print("ok   %s" % name)


# 1. a message is claimed, and the request is written down
reset()
run.main(["--claim"])
p = pending()
check("claim records the request", p.get("requested_at") and p.get("attempts") == 0, p)
check("claim advances the offset", (state.load("telegram", {}) or {}).get("offset") == 1001)
check("claim tells him it started", SENT and "بدأت" in SENT[0], SENT)

# 2. while a request is pending, a new message is not read and nothing doubles
reset(message="فيديو")
state.save("pending", {"topic": "", "requested_at": "2026-12-11T02:00:00Z", "attempts": 0})
run.main(["--claim"])
check("pending blocks a second claim", WORLD["polls"] == 0, WORLD)
check("pending survives the blocked claim", pending().get("requested_at") == "2026-12-11T02:00:00Z")

# 3. a failed produce keeps the request for the next fire
reset()
run.main(["--claim"])
SENT.clear()
WORLD["fails"] = 1
run.main(["--retry"])
p = pending()
check("a failure keeps the request", p.get("requested_at") and p.get("attempts") == 1, p)
check("a retryable failure is not reported as final", not SENT, SENT)

# 4. the next fire publishes it and clears the request
run.main(["--retry"])
check("the retry publishes", pending() == {}, pending())
check("he gets the link", SENT and "youtube.com/shorts/TEST0000001" in SENT[-1], SENT)

# 5. it is given up on only after the last attempt, and he is told
reset()
run.main(["--claim"])
SENT.clear()
WORLD["fails"] = 3
run.main(["--retry"])
check("attempt 1 keeps it", pending().get("attempts") == 1, pending())
run.main(["--retry"])
check("attempt 2 keeps it", pending().get("attempts") == 2, pending())
run.main(["--retry"])
check("attempt 3 drops it", pending() == {}, pending())
check("he is told it failed", SENT and "وقفت" in SENT[-1], SENT)

# 6. a daily narration quota is reported at once and not retried all night
reset()
run.main(["--claim"])
SENT.clear()
WORLD["fails"] = 1
WORLD["error"] = "daily quota reached for gemini-2.5-flash-preview-tts: 429"
run.main(["--retry"])
check("quota clears the request", pending() == {}, pending())
check("quota is explained in Arabic", SENT and "الصوت" in SENT[-1], SENT)

print("all checks passed")
