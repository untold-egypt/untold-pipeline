"""Real historical images from Wikimedia Commons, with licence and credit. No generated images."""
import re
import time

import requests

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "UntoldEgyptPipeline/1.0 (personal history channel; omer1442009i@gmail.com)"}
OK_LICENCE_HINTS = ("public domain", "cc0", "cc by", "cc-by", "pd-", "pd ")


def _strip_html(s):
    return re.sub(r"<[^>]+>", "", s or "").strip()


def search(query, limit=12, width=1600, timeout=40):
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": limit,
        "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": width,
    }
    r = requests.get(API, params=params, headers=UA, timeout=timeout)
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    out = []
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}

        def field(name):
            return _strip_html((meta.get(name) or {}).get("value", ""))

        licence = field("LicenseShortName")
        if not any(h in licence.lower() for h in OK_LICENCE_HINTS):
            continue
        if int(info.get("width") or 0) < 1200:
            continue
        out.append({
            "title": page.get("title", ""),
            "url": info.get("thumburl") or info.get("url"),
            "page": "https://commons.wikimedia.org/wiki/" + page.get("title", "").replace(" ", "_"),
            "licence": licence,
            "artist": field("Artist") or "",
            "credit_field": field("Credit") or field("Attribution") or "",
            "description": field("ImageDescription")[:300],
            "width": info.get("width"),
            "height": info.get("height"),
        })
    return out


def fetch(query, dest, prefer_portrait=True, timeout=90):
    """Try the query, then progressively shorter versions of it, so one stray word cannot lose the shot."""
    words = query.split()
    tries = [query]
    if len(words) > 3:
        tries.append(" ".join(words[:-1]))
    if len(words) > 2:
        tries.append(" ".join(words[:2]))
    cands = []
    for q in tries:
        cands = search(q)
        if cands:
            break
    if not cands:
        return None
    if prefer_portrait:
        cands.sort(key=lambda c: 0 if (c["height"] or 0) >= (c["width"] or 0) else 1)
    pick = cands[0]
    # Wikimedia throttles bursts, so back off instead of failing the whole run.
    last = None
    for attempt in range(4):
        r = requests.get(pick["url"], headers=UA, timeout=timeout)
        if r.status_code == 200:
            dest.write_bytes(r.content)
            pick["path"] = str(dest)
            return pick
        last = r
        if r.status_code in (429, 503):
            time.sleep(10 * (attempt + 1))
            continue
        break
    last.raise_for_status()
    pick["path"] = str(dest)
    return pick


MUSEUMS = ("Museo Egizio", "British Museum", "Metropolitan Museum", "Louvre", "Brooklyn Museum",
           "Agyptisches Museum", "Rijksmuseum", "Petrie Museum", "Oriental Institute")


def maker(img):
    """Name the photographer or the holding museum. A licence alone is not a credit."""
    for candidate in (img.get("artist"), img.get("credit_field")):
        cand = re.sub(r"\s+", " ", candidate or "").strip()
        if cand and cand.lower() not in ("unknown", "unknown author", "anonymous"):
            return cand[:70]
    title = img.get("title", "")
    for museum in MUSEUMS:
        if museum.lower() in title.lower():
            return museum
    return ""


def credit_line(img, template="{artist} / Wikimedia Commons / {licence}"):
    return template.format(artist=maker(img) or "Wikimedia Commons",
                           licence=img.get("licence", ""))
