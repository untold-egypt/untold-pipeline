"""One-off metadata fix for the Untold Egypt channel. Prints before/after. No secrets printed."""
import json, os, sys, requests

MODE = os.environ.get("MODE", "probe").strip()
CID = os.environ["YT_CLIENT_ID"].strip(); CS = os.environ["YT_CLIENT_SECRET"].strip(); RT = os.environ["YT_REFRESH_TOKEN"].strip()
r = requests.post("https://oauth2.googleapis.com/token", data={"grant_type": "refresh_token", "client_id": CID,
                  "client_secret": CS, "refresh_token": RT}, timeout=30)
if r.status_code != 200:
    print("token error", r.status_code); sys.exit(1)
H = {"Authorization": "Bearer " + r.json()["access_token"]}

TITLES = {
 "FBUwcwAlJUo": "Ancient Egypt Paid Its Workers in Bread and Beer",
 "5J53DR9yZlw": "History's First Strike: Tomb Workers Walked Out Over Grain",
 "3Hv_Rb1qdSY": "Inside a Tomb Worker's House: Four Rooms and a Roof",
 "d-LWSAxAYPo": "Water Was a Ration: Who Carried It in Ancient Egypt",
 "PmmeC7OmRKs": "Linen, Natron and a Washerman: Laundry in Ancient Egypt",
}
TAGS = {
 "FBUwcwAlJUo": ["ancient egypt", "deir el medina", "egyptian workers", "bread and beer", "ancient egypt wages", "daily life in ancient egypt", "wadi al jarf", "history", "shorts"],
 "5J53DR9yZlw": ["ancient egypt", "deir el medina", "first strike", "strike papyrus", "ramesses iii", "ancient egypt workers", "turin papyrus", "history", "shorts"],
 "nBd2EVzw3CE": ["ancient egypt", "deir el medina", "absence register", "british museum", "ostraca", "daily life in ancient egypt", "history", "shorts"],
 "LZ0mLO0TGJA": ["ancient egypt", "scribes", "ostracon", "kemyt", "museo egizio", "ancient egypt writing", "deir el medina", "history", "shorts"],
 "3Hv_Rb1qdSY": ["ancient egypt", "deir el medina", "ancient egypt houses", "mudbrick", "daily life in ancient egypt", "history", "shorts"],
 "d-LWSAxAYPo": ["ancient egypt", "deir el medina", "ancient egypt water", "rations", "daily life in ancient egypt", "history", "shorts"],
 "PmmeC7OmRKs": ["ancient egypt", "deir el medina", "ancient egypt laundry", "linen", "natron", "daily life in ancient egypt", "history", "shorts"],
 "6iMz4_5EfGw": ["ancient egypt", "museo egizio", "deir el medina", "history", "shorts"],
}
CHANNEL_KEYWORDS = ("ancient egypt, egyptian history, deir el medina, daily life in ancient egypt, egyptology, "
                    "ostraca, papyri, ancient egypt workers, history shorts, ancient history")
PRIVATE = {"6iMz4_5EfGw"}

def get_videos(ids):
    x = requests.get("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=40,
                     params={"part": "snippet,status", "id": ",".join(ids)})
    x.raise_for_status()
    return {i["id"]: i for i in x.json()["items"]}

def update(vid, body):
    x = requests.put("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=40,
                     params={"part": body.pop("_part")}, json=body)
    return x.status_code, x.text[:300]

ids = list(TAGS.keys())
cur = get_videos(ids)
print("=== BEFORE")
for vid in ids:
    s = cur[vid]["snippet"]
    print(vid, "|", cur[vid]["status"].get("privacyStatus"), "| cat", s.get("categoryId"), "|", s.get("title"))
    print("    tags:", s.get("tags"))

if MODE == "apply":
    print("=== APPLY")
    for vid in ids:
        it = cur[vid]
        s = dict(it["snippet"])
        new_s = {"title": TITLES.get(vid, s.get("title")), "description": s.get("description", ""),
                 "categoryId": "27", "tags": TAGS.get(vid, s.get("tags") or [])}
        for k in ("defaultLanguage", "defaultAudioLanguage"):
            if s.get(k):
                new_s[k] = s[k]
        code, txt = update(vid, {"_part": "snippet", **new_s})
        print("snippet", vid, code, txt if code >= 300 else "ok")
        if vid in PRIVATE:
            st = dict(it["status"])
            body = {"_part": "status", "privacyStatus": "private"}
            for k in ("license", "embeddable", "publicStatsViewable", "selfDeclaredMadeForKids"):
                if k in st:
                    body[k] = st[k]
            code, txt = update(vid, body)
            print("status", vid, code, txt if code >= 300 else "private ok")
    # channel keywords
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels", headers=H, timeout=40,
                      params={"part": "brandingSettings", "mine": "true"}).json()
    bs = ch["items"][0]["brandingSettings"]
    chan = dict(bs.get("channel") or {})
    chan["keywords"] = CHANNEL_KEYWORDS
    body = {"brandingSettings": {"channel": chan}}
    x = requests.put("https://www.googleapis.com/youtube/v3/channels", headers=H, timeout=40,
                     params={"part": "brandingSettings"}, json=body)
    print("channel keywords", x.status_code, x.text[:300] if x.status_code >= 300 else "ok")

print("=== AFTER")
cur = get_videos(ids)
for vid in ids:
    s = cur[vid]["snippet"]
    print(vid, "|", cur[vid]["status"].get("privacyStatus"), "| cat", s.get("categoryId"), "|", s.get("title"))
    print("    tags:", s.get("tags"))
