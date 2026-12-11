"""Ask Google which redirect URIs this OAuth client accepts. Prints classifications only."""
import os, requests
CID = os.environ["YT_CLIENT_ID"].strip()
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl https://www.googleapis.com/auth/yt-analytics.readonly"
cands = ["http://localhost", "http://localhost:8080", "http://127.0.0.1:8080",
         "urn:ietf:wg:oauth:2.0:oob", "https://developers.google.com/oauthplayground",
         "https://untold-egypt.github.io/"]
for c in cands:
    try:
        r = requests.get("https://accounts.google.com/o/oauth2/v2/auth", timeout=25, allow_redirects=False, params={
            "client_id": CID, "response_type": "code", "access_type": "offline", "prompt": "consent",
            "include_granted_scopes": "true", "redirect_uri": c, "scope": SCOPE})
    except Exception as e:
        print(c, "ERR", type(e).__name__); continue
    t = r.text.lower(); loc = r.headers.get("location", "")
    if "redirect_uri_mismatch" in t:
        verdict = "REJECTED redirect_uri_mismatch"
    elif "invalid_client" in t or "oauth client was not found" in t:
        verdict = "CLIENT PROBLEM"
    elif r.status_code in (301, 302, 303) and "servicelogin" in loc.lower():
        verdict = "ACCEPTED (served sign-in)"
    elif "consent" in t:
        verdict = "ACCEPTED (served consent)"
    else:
        verdict = "UNKNOWN"
    print("%-52s %s %s" % (c, r.status_code, verdict))
