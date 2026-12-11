"""Read-only probe of the channel's API access. Prints no secrets."""
import json, os, sys, requests

CID = os.environ["YT_CLIENT_ID"].strip()
CS = os.environ["YT_CLIENT_SECRET"].strip()
RT = os.environ["YT_REFRESH_TOKEN"].strip()

r = requests.post("https://oauth2.googleapis.com/token", data={
    "grant_type": "refresh_token", "client_id": CID, "client_secret": CS, "refresh_token": RT}, timeout=30)
print("token status:", r.status_code)
if r.status_code != 200:
    print("token error:", r.text[:400]); sys.exit(0)
at = r.json()["access_token"]
H = {"Authorization": "Bearer " + at}

ti = requests.get("https://oauth2.googleapis.com/tokeninfo", params={"access_token": at}, timeout=30).json()
print("granted scopes:", ti.get("scope"))
print("expires_in:", ti.get("expires_in"))

def g(url, **kw):
    x = requests.get(url, headers=H, timeout=40, **kw)
    print("--", url.split("?")[0].split("/")[-1], x.status_code)
    return x

ch = g("https://www.googleapis.com/youtube/v3/channels", params={
    "part": "snippet,brandingSettings,statistics,contentDetails", "mine": "true"})
print(json.dumps(ch.json(), ensure_ascii=False)[:2500])

ids = "FBUwcwAlJUo,5J53DR9yZlw,nBd2EVzw3CE,LZ0mLO0TGJA,3Hv_Rb1qdSY,d-LWSAxAYPo,6iMz4_5EfGw,PmmeC7OmRKs"
v = g("https://www.googleapis.com/youtube/v3/videos", params={
    "part": "snippet,statistics,status,contentDetails", "id": ids})
if v.status_code == 200:
    for it in v.json().get("items", []):
        s = it["snippet"]; st = it["statistics"]; sta = it["status"]
        print(it["id"], "|", st.get("viewCount"), "v", st.get("likeCount"), "l", st.get("commentCount"), "c |",
              it["contentDetails"].get("duration"), "|", sta.get("privacyStatus"), "|", s.get("categoryId"), "|",
              s.get("title"))
        print("    tags:", s.get("tags"))
else:
    print(v.text[:400])

base = "https://youtubeanalytics.googleapis.com/v2/reports"
a1 = g(base, params={"ids": "channel==MINE", "startDate": "2026-12-09", "endDate": "2026-12-11",
                     "metrics": "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,shares,subscribersGained",
                     "dimensions": "video", "sort": "-views"})
print(json.dumps(a1.json(), ensure_ascii=False)[:2000])
a2 = g(base, params={"ids": "channel==MINE", "startDate": "2026-12-09", "endDate": "2026-12-11",
                     "metrics": "views,impressions,impressionClickThroughRate", "dimensions": "video"})
print("impressions probe:", a2.text[:800])
a3 = g(base, params={"ids": "channel==MINE", "startDate": "2026-12-09", "endDate": "2026-12-11",
                     "metrics": "views,estimatedMinutesWatched", "dimensions": "insightTrafficSourceType", "sort": "-views"})
print("traffic probe:", a3.text[:1200])
