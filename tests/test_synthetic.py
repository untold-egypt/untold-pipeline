"""Offline checks for the altered-content disclosure gate."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import run, youtube  # noqa: E402

fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


class R:
    def __init__(self, code, body=None, headers=None):
        self.status_code = code
        self._b = body or {}
        self.headers = headers or {}
        self.text = json.dumps(self._b)

    def json(self):
        return self._b


calls = []


def fake_post(url, **kw):
    calls.append(("insert", json.loads(kw["data"])))
    return R(200, {}, {"Location": "https://upload.example/x"})


def fake_put(url, **kw):
    if "upload.example" in url:
        calls.append(("bytes", None))
        return R(200, {"id": "VID123", "status": {"privacyStatus": "public",
                                                 "selfDeclaredMadeForKids": False,
                                                 "madeForKids": False,
                                                 "containsSyntheticMedia": True}})
    body = json.loads(kw["data"])
    calls.append(("status", body))
    echo = dict(body["status"])
    return R(200, {"id": body["id"], "status": echo})


youtube.requests.post = fake_post
youtube.requests.put = fake_put
youtube.access_token = lambda *a, **k: "TOK"
creds = {"client_id": "a", "client_secret": "b", "refresh_token": "c"}
p = Path("/tmp/x.mp4")
p.write_bytes(b"0" * 16)

res = youtube.upload(p, "T", "D", ["t"], 27, "public", creds, synthetic=True)
check("insert carries containsSyntheticMedia", calls[0][1]["status"].get("containsSyntheticMedia") is True)
check("insert keeps madeForKids false", calls[0][1]["status"]["selfDeclaredMadeForKids"] is False)
check("insert echoes the disclosure", (res.get("status") or {}).get("containsSyntheticMedia") is True)

calls.clear()
youtube.upload(p, "T", "D", ["t"], 27, "public", creds)
check("no clips, no disclosure", "containsSyntheticMedia" not in calls[0][1]["status"])

calls.clear()
out = youtube.set_status("VID123", {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                                    "madeForKids": False, "uploadStatus": "processed"},
                         creds, containsSyntheticMedia=True)
body = calls[-1][1]["status"]
check("repair keeps privacy", body["privacyStatus"] == "public")
check("repair writes the disclosure", body["containsSyntheticMedia"] is True)
check("repair drops read-only fields", "madeForKids" not in body and "uploadStatus" not in body)

# run.upload_final: the gate itself
def wire(insert_echo, repair_echo):
    state = {"status_calls": []}

    def fake_upload(*a, **k):
        state["asked"] = k.get("synthetic")
        return {"id": "VID123", "status": insert_echo}

    def fake_set_status(vid, status, creds_, **ov):
        state["status_calls"].append(ov)
        return repair_echo

    youtube.upload = fake_upload
    youtube.set_status = fake_set_status
    youtube.wait_public = lambda *a, **k: (True, {})
    youtube.outside_check = lambda *a, **k: (True, "title")
    run.quota.record = lambda vid: None
    run._pending = lambda: {}
    run._save_pending = lambda p: None
    run.config.env = lambda name, required=True: "x"
    return state


good = {"privacyStatus": "public", "containsSyntheticMedia": True}
bad = {"privacyStatus": "public"}

st = wire(good, good)
res = run.upload_final({"upload": {}}, p, "T", "D", synthetic=True)
check("echo present, no repair needed", res["synthetic_disclosure"] is True and st["status_calls"] == [])

st = wire(bad, good)
res = run.upload_final({"upload": {}}, p, "T", "D", synthetic=True)
check("missing echo is repaired on the video",
      res["synthetic_disclosure"] is True and len(st["status_calls"]) == 1
      and st["status_calls"][0].get("containsSyntheticMedia") is True
      and st["status_calls"][0].get("privacyStatus") == "public"
      and st["status_calls"][0].get("selfDeclaredMadeForKids") is False)

# An insert response with no status at all: the repair must still publish it.
st = wire({}, good)
res = run.upload_final({"upload": {}}, p, "T", "D", synthetic=True)
check("an empty echo is repaired and stays public",
      res["synthetic_disclosure"] is True
      and st["status_calls"][0].get("privacyStatus") == "public")

# A repair that comes back private must not be reported as a good publish.
st = wire(bad, {"privacyStatus": "private", "containsSyntheticMedia": True})
try:
    run.upload_final({"upload": {}}, p, "T", "D", synthetic=True)
    check("a repair that lands private is refused", False)
except RuntimeError as exc:
    check("a repair that lands private is refused", "not public" in str(exc) or "private" in str(exc))

st = wire(bad, bad)
try:
    run.upload_final({"upload": {}}, p, "T", "D", synthetic=True)
    check("refuses to stay public undisclosed", False)
except RuntimeError as exc:
    check("refuses to stay public undisclosed", "back to private" in str(exc))
check("takes the video private when the disclosure will not stick",
      len(st["status_calls"]) == 2 and st["status_calls"][1] == {"privacyStatus": "private"})

st = wire(bad, bad)
res = run.upload_final({"upload": {}}, p, "T", "D", synthetic=False)
check("a still-only cut asks for no disclosure", res["synthetic_disclosure"] is False and st["status_calls"] == [] and st["asked"] is False)

print()
print("FAILED: %d" % len(fails) if fails else "all checks passed")
sys.exit(1 if fails else 0)
