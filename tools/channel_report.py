"""Pull every per-video number the APIs will give us, and say which calls failed.

Runs inside GitHub Actions because that is where the channel's OAuth secrets
live. Writes /tmp/untold-report/report.json: one entry per API call with either
its data or the error the API returned, so a metric that is unavailable is
recorded as unavailable rather than silently missing.
"""
import datetime as dt
import json
import os
import pathlib
import sys

import requests

OUT = pathlib.Path(os.environ.get("REPORT_DIR", "/tmp/untold-report"))
OUT.mkdir(parents=True, exist_ok=True)
CHANNEL = "UClvl6LagJiqtYFNQZ2LZLaA"
DATA = "https://www.googleapis.com/youtube/v3"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
REPORT = {"generated_at": dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "calls": {}}


def token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YT_CLIENT_ID"],
        "client_secret": os.environ["YT_CLIENT_SECRET"],
        "refresh_token": os.environ["YT_REFRESH_TOKEN"],
        "grant_type": "refresh_token"}, timeout=60)
    body = r.json()
    REPORT["calls"]["token"] = {"ok": r.status_code == 200,
                                "status": r.status_code,
                                "scope": body.get("scope", ""),
                                "error": None if r.status_code == 200 else body}
    if r.status_code != 200:
        (OUT / "report.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
        print("token exchange failed:", body.get("error"))
        sys.exit(0)
    return body["access_token"]


def get(name, url, token_value, params):
    r = requests.get(url, headers={"Authorization": "Bearer " + token_value},
                     params=params, timeout=90)
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        body = {"raw": r.text[:400]}
    REPORT["calls"][name] = {"ok": r.status_code == 200, "status": r.status_code, "data": body}
    print("%-28s %s" % (name, r.status_code))
    return body if r.status_code == 200 else None


def analytics(name, token_value, dims, metrics, start, end, extra=None):
    params = {"ids": "channel==MINE", "startDate": start, "endDate": end,
              "dimensions": dims, "metrics": metrics, "maxResults": 200}
    params.update(extra or {})
    return get(name, ANALYTICS, token_value, params)


def main():
    tok = token()
    today = dt.date.today()
    end = (today - dt.timedelta(days=1)).isoformat()
    d90 = (today - dt.timedelta(days=90)).isoformat()
    d28 = (today - dt.timedelta(days=28)).isoformat()
    REPORT["windows"] = {"90d": [d90, end], "28d": [d28, end]}

    ch = get("channels", DATA + "/channels", tok,
             {"part": "contentDetails,snippet,statistics", "id": CHANNEL})
    uploads = ""
    if ch and ch.get("items"):
        REPORT["channel"] = ch["items"][0]
        uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

    ids = []
    if uploads:
        page = None
        while True:
            params = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
            if page:
                params["pageToken"] = page
            body = get("playlistItems" + (":" + page if page else ""), DATA + "/playlistItems",
                       tok, params)
            if not body:
                break
            ids += [i["contentDetails"]["videoId"] for i in body.get("items", [])]
            page = body.get("nextPageToken")
            if not page:
                break
    REPORT["video_ids"] = ids

    videos = []
    for i in range(0, len(ids), 50):
        body = get("videos:%d" % (i // 50), DATA + "/videos", tok,
                   {"part": "snippet,statistics,status,contentDetails,topicDetails",
                    "id": ",".join(ids[i:i + 50])})
        if body:
            videos += body.get("items", [])
    REPORT["videos"] = videos

    for label, start in (("90d", d90), ("28d", d28)):
        analytics("core_" + label, tok, "video",
                  "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                  "subscribersGained,likes,comments,shares", start, end)
        analytics("traffic_" + label, tok, "video,insightTrafficSourceType", "views", start, end)
        analytics("impressions_" + label, tok, "video",
                  "impressions,impressionClickThroughRate,views", start, end)
        analytics("impressions_day_" + label, tok, "day",
                  "impressions,impressionClickThroughRate,views", start, end)
        analytics("country_" + label, tok, "video,country", "views", start, end)

    (OUT / "report.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    print("wrote", OUT / "report.json", len(json.dumps(REPORT)), "bytes")


if __name__ == "__main__":
    main()
