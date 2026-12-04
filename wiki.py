"""Wikipedia as the grounding source for STATIC (non-news) facts.

Static GK questions and "concepts behind the news" are written only from Wikipedia text fetched here, so facts come from
a real reference rather than the model's memory. Requests identify the app honestly (Wikimedia's API policy), are
paced, and every page is cached in MongoDB (collection wiki_cache, refreshed after 30 days).
"""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import timedelta

import db

API = "https://en.wikipedia.org/w/api.php"
UA = {"User-Agent": "DispatchStudyApp/1.0 (personal, non-commercial UPSC study tool; python-urllib)"}
_pace = threading.Lock()
_last = [0.0]


def _get(params: dict) -> dict:
    with _pace:                                  # be polite: at most ~4 requests a second from this app
        wait = 0.25 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    url = API + "?" + urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(2 + attempt * 3)
                continue
            raise
    return {}


def search(query: str, limit: int = 3) -> list[str]:
    """Best-matching article titles for a query."""
    d = _get({"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "srprop": ""})
    return [x["title"] for x in d.get("query", {}).get("search", [])]


def page(title: str, max_chars: int = 5000) -> dict | None:
    """Plain-text extract of an article (intro plus the first sections). Cached in MongoDB."""
    key = title.strip().lower()
    col = None
    try:
        col = db.database().wiki_cache
        hit = col.find_one({"_id": key})
        if hit and hit["fetched"] > db.now() - timedelta(days=30):
            return hit["page"] if hit.get("page") else None
    except Exception:  # noqa: BLE001 - work without the cache if MongoDB is unavailable
        col = None
    d = _get({"action": "query", "prop": "extracts|info", "explaintext": 1, "exsectionformat": "plain", "redirects": 1,
              "inprop": "url", "titles": title})
    pages = d.get("query", {}).get("pages", [])
    p = pages[0] if pages else {}
    result = None
    if p and not p.get("missing") and p.get("extract"):
        text = p["extract"]
        cut = text.find("\nReferences\n")         # drop reference lists / see-also tails
        result = {"title": p["title"], "url": p.get("fullurl") or "https://en.wikipedia.org/wiki/" + urllib.parse.quote(p["title"].replace(" ", "_")),
                  "text": (text[:cut] if cut > 0 else text)[:max_chars]}
    if col is not None:
        col.update_one({"_id": key}, {"$set": {"page": result, "fetched": db.now()}}, upsert=True)
    return result


def lookup(query: str, max_chars: int = 5000) -> dict | None:
    """Search, then fetch the best article; None if nothing suitable."""
    try:
        exact = page(query, max_chars)
        if exact:
            return exact
        for t in search(query, 2):
            p = page(t, max_chars)
            if p:
                return p
    except Exception as e:  # noqa: BLE001
        print(f"[wiki] {query!r}: {e}")
    return None
