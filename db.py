"""MongoDB storage for Dispatch.

Collections (database name: MONGODB_DB, default "dispatch"):
  users          account: email (unique), name, password hash, timestamps
  sessions       login sessions (token stored hashed; auto-deleted by a TTL index when expired)
  activity       everything a user does: sign in/out, views, searches, refreshes, article opens, agent messages
  articles       every news article we have fetched (shared), with its AI summary + vocabulary
  user_articles  which articles each user saw / opened (views, first/last seen)
  conversations  agent chats: every message, the tools the agent used, and any page action
"""
import hashlib
import os
import threading
import time
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING, MongoClient, UpdateOne
from pymongo.errors import DuplicateKeyError, PyMongoError  # noqa: F401 - re-exported

URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
DB_NAME = os.getenv("MONGODB_DB", "dispatch")

_db = None
_lock = threading.Lock()
_failed_at = 0.0


class DatabaseUnavailable(Exception):
    pass


def now() -> datetime:
    return datetime.now(timezone.utc)


def database():
    """Connect on first use (and reconnect after a failure, at most every 10 s)."""
    global _db, _failed_at
    if _db is not None:
        return _db
    with _lock:
        if _db is not None:
            return _db
        if time.time() - _failed_at < 10:
            raise DatabaseUnavailable("MongoDB is not reachable.")
        try:
            client = MongoClient(URI, serverSelectionTimeoutMS=5000, tz_aware=True)
            client.admin.command("ping")
            d = client[DB_NAME]
            _ensure_indexes(d)
            _db = d
        except PyMongoError as e:
            _failed_at = time.time()
            raise DatabaseUnavailable("MongoDB is not reachable. Check MONGODB_URI and that the server is running.") from e
    return _db


def _ensure_indexes(d):
    d.users.create_index("email", unique=True)
    d.sessions.create_index("expires_at", expireAfterSeconds=0)
    d.sessions.create_index("user_id")
    d.activity.create_index([("user_id", ASCENDING), ("at", DESCENDING)])
    d.articles.create_index("last_seen")
    d.user_articles.create_index([("user_id", ASCENDING), ("article_id", ASCENDING)], unique=True)
    d.user_articles.create_index([("user_id", ASCENDING), ("last_seen", DESCENDING)])
    d.user_articles.create_index([("user_id", ASCENDING), ("keywords", ASCENDING)])
    d.conversations.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)])


def article_id(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:24]


def oid(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


# ---------------- activity ----------------
def log_activity(user_id, kind: str, data: dict | None = None):
    database().activity.insert_one({"user_id": user_id, "type": kind, "data": data or {}, "at": now()})


def recent_activity(user_id, limit: int = 60) -> list[dict]:
    rows = database().activity.find({"user_id": user_id}).sort("at", DESCENDING).limit(limit)
    return [{"type": r["type"], "data": r.get("data", {}), "at": r["at"].isoformat()} for r in rows]


# ---------------- articles ----------------
def save_articles(items: list[dict], category: str, q: str, place: str):
    """Upsert every fetched article (shared across users); remembers where/why it was seen."""
    ops = []
    for it in items:
        add = {"places": place or "Worldwide"}
        add["queries" if q else "categories"] = q or category
        fields = {k: it.get(k) for k in ("title", "source", "section", "url", "published", "related")}
        fields["last_seen"] = now()
        if it.get("ai"):
            fields["ai"] = it["ai"]
        ops.append(UpdateOne({"_id": article_id(it["url"])},
                             {"$set": fields, "$setOnInsert": {"first_seen": now()}, "$addToSet": add}, upsert=True))
    if ops:
        database().articles.bulk_write(ops, ordered=False)


def save_ai(items: list[dict]):
    ops = [UpdateOne({"_id": article_id(it["url"])}, {"$set": {"ai": it["ai"], "full_text": it.get("full_text")}}) for it in items if it.get("ai")]
    if ops:
        database().articles.bulk_write(ops, ordered=False)


def record_user_articles(user_id, items: list[dict]):
    ops = []
    for it in items:
        ops.append(UpdateOne(
            {"user_id": user_id, "article_id": article_id(it["url"])},
            {"$set": {"title": it.get("title"), "source": it.get("source"), "url": it.get("url"),
                      "published": it.get("published"), "last_seen": now()},
             "$setOnInsert": {"first_seen": now(), "opened": False}, "$inc": {"views": 1}}, upsert=True))
    if ops:
        database().user_articles.bulk_write(ops, ordered=False)


def mark_opened(user_id, aid: str):
    database().user_articles.update_one({"user_id": user_id, "article_id": aid},
                                        {"$set": {"opened": True, "last_opened": now()}})


def user_article_list(user_id, opened_only: bool, limit: int = 60) -> list[dict]:
    flt = {"user_id": user_id, **({"opened": True} if opened_only else {})}
    rows = database().user_articles.find(flt).sort("last_seen", DESCENDING).limit(limit)
    return [{"aid": r["article_id"], "title": r.get("title"), "source": r.get("source"), "url": r.get("url"),
             "views": r.get("views", 1), "opened": r.get("opened", False), "last_seen": r["last_seen"].isoformat()} for r in rows]


# ---------------- personal keywords on articles ----------------
MAX_KEYWORDS = 12          # per article
MAX_KEYWORD_LEN = 40


def norm_keywords(raw) -> list[str]:
    """Trim, collapse spaces, drop a leading '#', cap the length, and de-duplicate case-insensitively (keeps your casing)."""
    out, seen = [], set()
    for k in raw or []:
        k = " ".join(str(k).replace("#", " ").split())[:MAX_KEYWORD_LEN].strip()
        if k and k.lower() not in seen:
            seen.add(k.lower())
            out.append(k)
    return out[:MAX_KEYWORDS]


def set_keywords(user_id, aid: str, keywords: list[str], meta: dict) -> list[str]:
    kws = norm_keywords(keywords)
    database().user_articles.update_one(
        {"user_id": user_id, "article_id": aid},
        {"$set": {"keywords": kws, "keywords_updated": now(),
                  **{k: meta[k] for k in ("title", "source", "url", "published") if meta.get(k)}},
         "$setOnInsert": {"first_seen": now(), "last_seen": now(), "opened": False, "views": 0}},
        upsert=True)
    return kws


def keywords_for(user_id, aids: list[str]) -> dict[str, list[str]]:
    if not aids:
        return {}
    rows = database().user_articles.find({"user_id": user_id, "article_id": {"$in": aids}, "keywords.0": {"$exists": True}},
                                         {"article_id": 1, "keywords": 1})
    return {r["article_id"]: r["keywords"] for r in rows}


MAX_NOTE = 4000


def set_note(user_id, aid: str, note: str, meta: dict) -> str:
    note = (note or "").strip()[:MAX_NOTE]
    database().user_articles.update_one(
        {"user_id": user_id, "article_id": aid},
        {"$set": {"note": note, "note_updated": now(), **{k: meta[k] for k in ("title", "source", "url", "published") if meta.get(k)}},
         "$setOnInsert": {"first_seen": now(), "last_seen": now(), "opened": False, "views": 0}},
        upsert=True)
    return note


def marks_for(user_id, aids: list[str]) -> dict[str, dict]:
    """Your keywords and note for each of these articles."""
    if not aids:
        return {}
    rows = database().user_articles.find({"user_id": user_id, "article_id": {"$in": aids},
                                          "$or": [{"keywords.0": {"$exists": True}}, {"note": {"$nin": [None, ""]}}]},
                                         {"article_id": 1, "keywords": 1, "note": 1})
    return {r["article_id"]: {"keywords": r.get("keywords", []), "note": r.get("note", "")} for r in rows}


def keyword_counts(user_id) -> list[dict]:
    rows = database().user_articles.aggregate([
        {"$match": {"user_id": user_id, "keywords.0": {"$exists": True}}},
        {"$unwind": "$keywords"},
        {"$group": {"_id": "$keywords", "count": {"$sum": 1}, "last": {"$max": "$keywords_updated"}}},
        {"$sort": {"count": -1, "last": -1}},
    ])
    return [{"keyword": r["_id"], "count": r["count"]} for r in rows]


def articles_with_keyword(user_id, keyword: str, limit: int = 200) -> list[dict]:
    rows = list(database().user_articles.find({"user_id": user_id, "keywords": keyword})
                .sort("keywords_updated", DESCENDING).limit(limit))
    full = {a["_id"]: a for a in database().articles.find({"_id": {"$in": [r["article_id"] for r in rows]}}, {"ai.summary": 1, "ai.tags": 1})}
    return [{"aid": r["article_id"], "title": r.get("title"), "source": r.get("source"), "url": r.get("url"), "published": r.get("published"),
             "keywords": r.get("keywords", []), "summary": ((full.get(r["article_id"]) or {}).get("ai") or {}).get("summary", ""),
             "tags": ((full.get(r["article_id"]) or {}).get("ai") or {}).get("tags", [])} for r in rows]


def rename_keyword(user_id, old: str, new: str) -> int:
    new = (norm_keywords([new]) or [""])[0]
    if not new:
        raise ValueError("The new keyword can't be empty.")
    col = database().user_articles
    n = 0
    for r in col.find({"user_id": user_id, "keywords": old}, {"keywords": 1}):
        kws = norm_keywords([new if k == old else k for k in r["keywords"]])    # merges if `new` was already there
        col.update_one({"_id": r["_id"]}, {"$set": {"keywords": kws, "keywords_updated": now()}})
        n += 1
    return n


def delete_keyword(user_id, keyword: str) -> int:
    return database().user_articles.update_many({"user_id": user_id, "keywords": keyword},
                                                {"$pull": {"keywords": keyword}}).modified_count


# ---------------- agent conversations ----------------
def new_conversation(user_id, first_text: str) -> ObjectId:
    t = now()
    res = database().conversations.insert_one({
        "user_id": user_id, "title": first_text.strip().replace("\n", " ")[:80] or "New chat",
        "created_at": t, "updated_at": t, "messages": [],
    })
    return res.inserted_id


def get_conversation(user_id, conv_id: str) -> dict | None:
    _id = oid(conv_id)
    return database().conversations.find_one({"_id": _id, "user_id": user_id}) if _id else None


def append_messages(user_id, conv_id: ObjectId, msgs: list[dict]):
    database().conversations.update_one(
        {"_id": conv_id, "user_id": user_id},
        {"$push": {"messages": {"$each": msgs, "$slice": -200}}, "$set": {"updated_at": now()}})


def list_conversations(user_id, limit: int = 50) -> list[dict]:
    rows = database().conversations.find({"user_id": user_id}, {"title": 1, "updated_at": 1, "messages": {"$slice": -1}}) \
        .sort("updated_at", DESCENDING).limit(limit)
    return [{"id": str(r["_id"]), "title": r["title"], "updated_at": r["updated_at"].isoformat()} for r in rows]


def delete_conversation(user_id, conv_id: str) -> bool:
    _id = oid(conv_id)
    return bool(_id) and database().conversations.delete_one({"_id": _id, "user_id": user_id}).deleted_count == 1
