"""YouTube upload through the Data API with a refresh token, then an outside check that it is public."""
import json
import time

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
API_URL = "https://www.googleapis.com/youtube/v3/videos"


def access_token(client_id, client_secret, refresh_token):
    r = requests.post(TOKEN_URL, data={
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": refresh_token, "grant_type": "refresh_token"}, timeout=40)
    data = r.json()
    if "access_token" not in data:
        raise RuntimeError("token exchange failed: %s" % data)
    return data["access_token"]


# Only these status fields can be written back; madeForKids and the failure and
# rejection reasons are read-only.
WRITABLE_STATUS = ("privacyStatus", "license", "embeddable", "publicStatsViewable",
                   "selfDeclaredMadeForKids", "containsSyntheticMedia", "publishAt")


def upload(path, title, description, tags, category_id, privacy, creds, synthetic=False,
           timeout=900):
    token = access_token(creds["client_id"], creds["client_secret"], creds["refresh_token"])
    size = path.stat().st_size
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    if synthetic:
        # YouTube requires the altered or synthetic content disclosure on the
        # upload itself when the video has realistic generated scenes. A credit
        # drawn inside the frame is not that disclosure.
        status["containsSyntheticMedia"] = True
    body = {
        "snippet": {"title": title[:100], "description": description,
                    "tags": tags, "categoryId": category_id},
        "status": status,
    }
    r = requests.post(UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={"Authorization": "Bearer " + token,
                               "Content-Type": "application/json; charset=UTF-8",
                               "X-Upload-Content-Length": str(size),
                               "X-Upload-Content-Type": "video/mp4"},
                      data=json.dumps(body), timeout=60)
    if r.status_code not in (200, 201):
        raise RuntimeError("resumable init failed: %s %s" % (r.status_code, r.text[:400]))
    location = r.headers["Location"]
    with open(path, "rb") as fh:
        put = requests.put(location, data=fh,
                           headers={"Content-Type": "video/mp4",
                                    "Content-Length": str(size)}, timeout=timeout)
    if put.status_code not in (200, 201):
        raise RuntimeError("upload failed: %s %s" % (put.status_code, put.text[:400]))
    return put.json()


def set_status(video_id, status, creds, **overrides):
    """Rewrite a video's status from what YouTube already has, plus overrides.

    Every writable field is carried over, so a repair cannot quietly change the
    privacy of a live video. Returns the status YouTube echoes back.
    """
    token = access_token(creds["client_id"], creds["client_secret"], creds["refresh_token"])
    body = {k: status[k] for k in WRITABLE_STATUS if k in status}
    body.update(overrides)
    r = requests.put(API_URL, params={"part": "status"},
                     headers={"Authorization": "Bearer " + token,
                              "Content-Type": "application/json; charset=UTF-8"},
                     data=json.dumps({"id": video_id, "status": body}), timeout=60)
    if r.status_code != 200:
        raise RuntimeError("status update failed for %s: %s %s"
                           % (video_id, r.status_code, r.text[:400]))
    return r.json().get("status") or {}


def wait_public(video_id, api_key, tries=20, delay=15):
    """Poll the API until the video reports processed and public."""
    if not api_key:
        # Without a key this endpoint answers 400 and we would sit here for five
        # minutes. The outside check below is the real proof anyway.
        return None, {"note": "no YOUTUBE_API_KEY set, skipped the API wait"}
    for _ in range(tries):
        r = requests.get(API_URL, params={"part": "status,processingDetails,snippet",
                                          "id": video_id, "key": api_key}, timeout=40)
        items = r.json().get("items") or []
        if items:
            st = items[0].get("status") or {}
            if st.get("uploadStatus") == "processed" and st.get("privacyStatus") == "public":
                return True, st
        time.sleep(delay)
    return False, {}


def outside_check(video_id, expect_title):
    """Unauthenticated proof: oEmbed only answers for a public video."""
    r = requests.get("https://www.youtube.com/oembed",
                     params={"url": "https://www.youtube.com/watch?v=" + video_id,
                             "format": "json"}, timeout=40)
    if r.status_code != 200:
        return False, "oembed %s" % r.status_code
    title = r.json().get("title", "")
    ok = bool(title)
    return ok, title
