"""Dispatch web server: sign-in, the page, location data, filtered news, the agent, and the user's history.

Run:  uvicorn app:app --host 0.0.0.0 --port 8000
"""
import hashlib
import json
import os
import threading
import time
import urllib.error
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo


def _load_env_file():
    """Read KEY=VALUE lines from .env next to this file (no extra dependency)."""
    f = Path(__file__).parent / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response  # noqa: E402
from google.genai import errors as genai_errors  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

import agent  # noqa: E402
import auth  # noqa: E402
import db  # noqa: E402
import geo  # noqa: E402
import news_agent  # noqa: E402
import upsc  # noqa: E402
import quiz  # noqa: E402
import docs  # noqa: E402
import compile as revision  # noqa: E402
import concepts  # noqa: E402
import pyq  # noqa: E402

TZ = ZoneInfo(os.getenv("TZ_NAME", "UTC"))             # e.g. Asia/Kolkata
BRIEFING_HOUR = int(os.getenv("BRIEFING_HOUR", "6"))   # pre-load the front page at this local hour
CACHE_SECONDS = int(os.getenv("CACHE_MINUTES", "180")) * 60
DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
CACHE_DIR = DATA_DIR / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
STATIC = Path(__file__).parent / "static"

app = FastAPI()
app.include_router(auth.router)
_entries: dict[str, dict] = {}
_key_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_gemini_slots = threading.Semaphore(2)  # at most 2 AI jobs at once (free-tier friendly)


@app.exception_handler(db.DatabaseUnavailable)
async def _db_down(request: Request, exc: db.DatabaseUnavailable):
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    """Refuse state-changing requests that come from another website."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-site request blocked."}, status_code=403)
    return await call_next(request)


def _safe(fn, *args):
    """Run a database side-effect; a storage hiccup must never break the news."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001
        print(f"[db] {getattr(fn, '__name__', 'op')} failed: {e}")


# ---------------- news cache ----------------
def _key(category, country, state, city, q="", day="", desk="") -> str:
    return "|".join(x.strip().lower() for x in (category, country, state, city, q, day, desk))


def _disk(key: str) -> Path:
    return CACHE_DIR / (hashlib.sha1(key.encode()).hexdigest()[:20] + ".json")


def _load(key: str) -> dict | None:
    if key in _entries:
        return _entries[key]
    p = _disk(key)
    if p.exists():
        try:
            _entries[key] = json.loads(p.read_text(encoding="utf-8"))
            return _entries[key]
        except Exception:  # noqa: BLE001
            return None
    return None


def _persist(key: str, e: dict):
    if e["status"] == "ready":
        _disk(key).write_text(json.dumps(e, ensure_ascii=False), encoding="utf-8")


def _fresh(e: dict | None) -> bool:
    if not e:
        return False
    age = time.time() - e["t"]
    return age < (60 if e["status"] == "error" else CACHE_SECONDS)


def _ai_error(exc: Exception) -> str:
    if news_agent.is_timeout(exc):
        return "Google's Gemini servers are responding too slowly right now. Please try again in a moment."
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        if code in (400, 401, 403) and "api key" in str(exc).lower():
            return "Invalid GEMINI_API_KEY. Check the key in your .env file."
        if code == 429:
            return "Gemini rate limit reached. Summaries will work again in a minute."
        if code in (500, 503, 504):
            return "Google's Gemini servers are overloaded right now (all models were busy). Please try again in a minute."
        return f"Gemini error ({code}): {getattr(exc, 'message', exc)}"
    return str(exc)


def _enrich_job(key: str, label: str, place: str):
    e = _entries[key]
    try:
        with _gemini_slots:
            if e["category"] == "upsc":     # reads each full article first, then summarises + tags it
                ai = upsc.enrich(e["items"])
            else:
                ai = news_agent.enrich(e["items"], label, place)
        for it in e["items"]:
            it["ai"] = ai.get(it["id"])
        e["ai_error"] = None
        _safe(db.save_ai, e["items"])           # keep summaries + vocabulary with the stored articles
    except Exception as exc:  # noqa: BLE001 - keep the headlines, report why summaries are missing
        e["ai_error"] = _ai_error(exc)
    e["status"] = "ready"
    e["t"] = time.time()
    _persist(key, e)


def get_news(category: str, country: str, state: str, city: str, force: bool = False, q: str = "", day: str = "", desk: str = "") -> dict:
    q = q.strip()[:200]
    day = day.strip() if q else ""          # a day filter only applies to searches
    if category not in news_agent.CAT or q:
        category = "top"
    if category == "upsc":                  # India-wide sources: location filters don't apply
        country = state = city = ""
        desk = desk if desk in upsc.DESK_IDS else "all"
    else:
        desk = ""
    key = _key(category, country, state, city, q, day, desk)
    with _guard:
        lock = _key_locks.setdefault(key, threading.Lock())
    with lock:
        e = _load(key)
        if _fresh(e) and not force and not (e["status"] == "ready" and e.get("ai_error") and time.time() - e["t"] > 60):
            return e
        iso2 = geo.iso2(country) if country else None
        place = ", ".join(x for x in (city, state, country) if x)
        if q:
            data = news_agent.collect_search(q, country, iso2, city or state, day)
            label = f"Search results for: {q}" + (f" (published {day})" if day else "")
        elif category == "upsc":
            data = upsc.collect(desk)
            label = "UPSC Desk"
            place = "India · " + dict(upsc.DESKS)[desk]
        else:
            data = news_agent.collect(category, country, iso2, state, city)
            label = news_agent.CAT[category]["label"]
        for it in data["items"]:
            it["aid"] = db.article_id(it["url"])
        e = {
            "t": time.time(), "day": datetime.now(TZ).date().isoformat(),
            "status": "enriching" if data["items"] else "ready", "ai_error": None,
            "category": category, "q": q, "date": day, "desk": desk, "place": place, "country": country, "state": state, "city": city,
            "requested_level": data["requested_level"], "counts": data["counts"], "items": data["items"],
        }
        _entries[key] = e
        _safe(db.save_articles, data["items"], category, q, place)   # store every article we fetch
        if all(it.get("ai") for it in data["items"]):         # e.g. Budget/Survey notes are already written
            e["status"] = "ready"
            if desk == "docs" and not data["items"]:
                e["place"] = "India · Budget & Survey — being prepared from indiabudget.gov.in, check back in a few minutes"
                _safe(docs.build)
        elif data["items"]:
            threading.Thread(target=_enrich_job, args=(key, label, place), daemon=True).start()
        return e


def scheduler():
    """After BRIEFING_HOUR each day, pre-load the front page so it's instant in the morning."""
    while True:
        try:
            if datetime.now(TZ).hour >= BRIEFING_HOUR:
                e = _load(_key("top", "", "", ""))
                if not e or e.get("day") != datetime.now(TZ).date().isoformat() or e["status"] == "error":
                    get_news("top", "", "", "", force=True)
        except Exception:  # noqa: BLE001
            pass
        _safe(quiz.run_due_schedules)          # weekly / monthly / ... quizzes the user scheduled
        time.sleep(300)


@app.on_event("startup")
def _startup():
    threading.Thread(target=scheduler, daemon=True).start()
    _safe(quiz.resume_unfinished)              # quizzes interrupted by a restart are prepared again
    try:
        if not docs.status()["documents"]:
            docs.build()                          # Budget + Economic Survey notes, once
    except Exception as exc:  # noqa: BLE001
        print(f"[docs] startup build skipped: {exc}")
    try:
        db.database()
        print(f"[db] connected to MongoDB database '{db.DB_NAME}'")
    except db.DatabaseUnavailable as e:
        print(f"[db] WARNING: {e}")


def _public(e: dict) -> dict:
    for it in e["items"]:
        it.setdefault("aid", db.article_id(it["url"]))
    return {
        "status": e["status"], "ai_error": e.get("ai_error"), "place": e["place"], "category": e["category"], "q": e.get("q", ""), "date": e.get("date", ""), "desk": e.get("desk", ""),
        "requested_level": e["requested_level"], "counts": e["counts"], "items": e["items"],
        "updated": datetime.fromtimestamp(e["t"], TZ).isoformat(timespec="seconds"),
    }


# ---------------- pages ----------------
@app.get("/healthz")
def healthz():
    """Used by the host to check the app is up (no sign-in needed; reveals nothing private)."""
    try:
        db.database()
        ok = True
    except db.DatabaseUnavailable:
        ok = False
    return {"ok": True, "database": ok}


@app.get("/login")
def login_page(request: Request):
    try:
        if auth.user_from_request(request):
            return RedirectResponse("/")
    except db.DatabaseUnavailable:
        pass
    return FileResponse(STATIC / "login.html", headers={"Cache-Control": "no-store"})


@app.get("/")
def index(request: Request):
    try:
        user = auth.user_from_request(request)
    except db.DatabaseUnavailable:
        user = None
    if not user:
        return RedirectResponse("/login")
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


# ---------------- data API (all require sign-in) ----------------
@app.get("/api/categories")
def categories(user: dict = Depends(auth.current_user)):
    return [{k: c[k] for k in ("id", "label", "icon")} for c in news_agent.CAT.values()]


def _geo(fn, *args):
    try:
        return fn(*args)
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as e:
        raise HTTPException(502, f"Location service unavailable: {e}") from e


@app.get("/api/desks")
def desks(user: dict = Depends(auth.current_user)):
    return [{"id": i, "label": label} for i, label in upsc.DESKS]


@app.get("/api/countries")
def countries(user: dict = Depends(auth.current_user)):
    return [c["name"] for c in _geo(geo.countries)]


@app.get("/api/states")
def states(country: str, user: dict = Depends(auth.current_user)):
    return _geo(geo.states, country)


@app.get("/api/cities")
def cities(country: str, state: str = "", user: dict = Depends(auth.current_user)):
    return _geo(geo.cities, country, state)


@app.get("/api/news")
def news(category: str = "top", country: str = "", state: str = "", city: str = "", q: str = "", day: str = "", desk: str = "",
         refresh: bool = False, poll: bool = False, user: dict = Depends(auth.current_user)):
    if state and not country or city and not country:
        raise HTTPException(400, "Choose a country first.")
    if day:
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(400, "day must be YYYY-MM-DD.") from None
    e = get_news(category, country, state, city, force=refresh, q=q, day=day, desk=desk)
    if not poll:  # polls just re-check AI progress; only real page loads count as activity
        kind = "refresh" if refresh else ("search" if e.get("q") else "view_news")
        _safe(db.record_user_articles, user["_id"], e["items"])
        _safe(db.log_activity, user["_id"], kind, {
            "category": e["category"], "q": e.get("q", ""), "day": e.get("date", ""), "desk": e.get("desk", ""), "country": country, "state": state, "city": city, "count": len(e["items"])})
    pub = _public(e)
    mine = {}
    try:
        mine = db.marks_for(user["_id"], [it["aid"] for it in pub["items"]])
    except Exception as exc:  # noqa: BLE001 - keywords/notes are a nice-to-have; never break the news
        print(f"[db] marks_for failed: {exc}")
    pub["items"] = [{**it, "my_keywords": mine.get(it["aid"], {}).get("keywords", []), "my_note": mine.get(it["aid"], {}).get("note", "")}
                    for it in pub["items"]]
    return pub


class ActivityIn(BaseModel):
    type: str
    aid: str = Field("", max_length=24)
    title: str = Field("", max_length=300)


@app.post("/api/activity")
def activity(body: ActivityIn, user: dict = Depends(auth.current_user)):
    """Client-reported activity (currently: opening an article)."""
    if body.type != "open_article" or not body.aid.isalnum():
        raise HTTPException(400, "Unsupported activity.")
    db.mark_opened(user["_id"], body.aid)
    db.log_activity(user["_id"], "open_article", {"aid": body.aid, "title": body.title})
    return {"ok": True}


# ---------------- personal keywords ----------------
class KeywordsIn(BaseModel):
    keywords: list[str] = Field(default_factory=list, max_length=30)
    title: str = Field("", max_length=400)
    url: str = Field("", max_length=2000)
    source: str = Field("", max_length=200)
    published: str | None = None


class RenameIn(BaseModel):
    new: str = Field(min_length=1, max_length=80)


def _aid_ok(aid: str):
    if not (len(aid) == 24 and aid.isalnum()):
        raise HTTPException(400, "Unknown article.")


@app.put("/api/articles/{aid}/keywords")
def article_keywords(aid: str, body: KeywordsIn, user: dict = Depends(auth.current_user)):
    """Set your own keywords for one article (replaces the list)."""
    _aid_ok(aid)
    if body.url and not body.url.startswith(("http://", "https://")):
        raise HTTPException(400, "Bad article link.")
    kws = db.set_keywords(user["_id"], aid, body.keywords, body.model_dump())
    _safe(db.log_activity, user["_id"], "keywords_set", {"aid": aid, "title": body.title[:200], "keywords": kws})
    return {"aid": aid, "keywords": kws}


@app.get("/api/keywords")
def keywords_list(user: dict = Depends(auth.current_user)):
    return db.keyword_counts(user["_id"])


@app.get("/api/keywords/articles")
def keyword_articles(k: str, user: dict = Depends(auth.current_user)):
    return db.articles_with_keyword(user["_id"], k[:80])


@app.post("/api/keywords/rename")
def keyword_rename(k: str, body: RenameIn, user: dict = Depends(auth.current_user)):
    try:
        n = db.rename_keyword(user["_id"], k[:80], body.new)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"renamed": n}


@app.delete("/api/keywords")
def keyword_delete(k: str, user: dict = Depends(auth.current_user)):
    return {"removed_from": db.delete_keyword(user["_id"], k[:80])}


# ---------------- notes, concepts, revision PDF ----------------
class NoteIn(BaseModel):
    note: str = Field("", max_length=4000)
    title: str = Field("", max_length=400)
    url: str = Field("", max_length=2000)
    source: str = Field("", max_length=200)
    published: str | None = None


@app.put("/api/articles/{aid}/note")
def article_note(aid: str, body: NoteIn, user: dict = Depends(auth.current_user)):
    _aid_ok(aid)
    if body.url and not body.url.startswith(("http://", "https://")):
        raise HTTPException(400, "Bad article link.")
    return {"aid": aid, "note": db.set_note(user["_id"], aid, body.note, body.model_dump())}


@app.get("/api/concepts/{aid}")
def concepts_get(aid: str, user: dict = Depends(auth.current_user)):
    _aid_ok(aid)
    return concepts.get(aid) or {"concepts": [], "questions": [], "missing": True}


@app.post("/api/concepts/{aid}")
def concepts_build(aid: str, user: dict = Depends(auth.current_user)):
    """Find the static concepts behind a story (Wikipedia-grounded) with practice questions. ~20-40 s the first time."""
    _aid_ok(aid)
    try:
        with _gemini_slots:
            out = concepts.build(aid)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, _ai_error(exc)) from exc
    _safe(db.log_activity, user["_id"], "concepts_opened", {"aid": aid, "concepts": [c["name"] for c in out.get("concepts", [])]})
    return out


@app.get("/api/export/pdf")
def export_pdf(month: str = "", start: str = "", end: str = "", group: str = "keywords", scope: str = "tagged",
               user: dict = Depends(auth.current_user)):
    """Your tagged/annotated articles for a month or date range as a revision PDF, grouped by keyword or syllabus tag."""
    try:
        if month:
            s, e = revision.month_range(month)
        else:
            s, e = datetime.strptime(start, "%Y-%m-%d").date(), datetime.strptime(end, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "Pick a month (YYYY-MM) or a start and end date.") from None
    if e < s or (e - s).days > 366:
        raise HTTPException(400, "The range must be between 1 day and 1 year.")
    pdf, n = revision.build_pdf(user["_id"], user.get("name") or user["email"].split("@")[0], s, e,
                                "syllabus" if group == "syllabus" else "keywords", "all" if scope == "all" else "tagged")
    _safe(db.log_activity, user["_id"], "revision_pdf", {"start": s.isoformat(), "end": e.isoformat(), "articles": n, "group": group})
    name = f"dispatch-revision-{s.isoformat()}_{e.isoformat()}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------- PYQ bank + official documents + progress ----------------
class KeyIn(BaseModel):
    year: int
    text: str = Field(min_length=3, max_length=20000)


@app.get("/api/pyq/status")
def pyq_status(user: dict = Depends(auth.current_user)):
    return pyq.status()


@app.post("/api/pyq/build")
def pyq_build(user: dict = Depends(auth.current_user)):
    return {"started": pyq.build()}


@app.post("/api/pyq/key")
def pyq_key(body: KeyIn, user: dict = Depends(auth.current_user)):
    n = pyq.import_key(body.year, body.text)
    if not n:
        raise HTTPException(400, "No answers recognised. Use lines like '1 a', '2-c', '3: (b)'.")
    return {"updated": n}


@app.get("/api/docs/status")
def docs_status(user: dict = Depends(auth.current_user)):
    return docs.status()


@app.post("/api/docs/build")
def docs_build(user: dict = Depends(auth.current_user)):
    return {"started": docs.build(force=True)}


@app.get("/api/progress")
def progress(user: dict = Depends(auth.current_user)):
    return quiz.progress(user["_id"])


# ---------------- agent + saved chats ----------------
class AgentIn(BaseModel):
    conversation_id: str | None = None
    text: str = Field(min_length=1, max_length=4000)
    context: dict = {}
    retry: bool = False          # re-send of a message whose reply failed (don't save the question twice)


def _note(action: dict | None) -> str:
    if not action:
        return ""
    if action["type"] == "quiz":
        return "↗ Quiz is being prepared — opening the Quiz desk"
    if action["type"] == "search":
        return f"↗ Showing results for “{action['q']}”" + (f" · {action['day']}" if action.get("day") else "") + " on the page"
    return "↗ Page updated"


@app.post("/api/agent")
def agent_chat(body: AgentIn, user: dict = Depends(auth.current_user)):
    """Chat with the tool-using Gemini agent; the whole conversation is saved to MongoDB."""
    uid = user["_id"]
    if body.conversation_id:
        conv = db.get_conversation(uid, body.conversation_id)
        if not conv:
            raise HTTPException(404, "That chat no longer exists.")
        cid, history = conv["_id"], conv["messages"]
    else:
        cid, history = db.new_conversation(uid, body.text), []
    again = body.retry and bool(history) and history[-1]["role"] == "user" and history[-1]["text"] == body.text
    if not again:
        db.append_messages(uid, cid, [{"role": "user", "text": body.text, "at": db.now()}])  # saved even if the AI call fails
    msgs = [{"role": m["role"], "text": m["text"]} for m in history] + ([] if again else [{"role": "user", "text": body.text}])
    try:
        with _gemini_slots:
            out = agent.run(msgs, body.context, news_agent.generate, user_id=uid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as exc:  # noqa: BLE001
        # include the chat id so a retry continues THIS chat (the question is already saved in it)
        return JSONResponse({"detail": _ai_error(exc), "conversation_id": str(cid)}, status_code=502)
    db.append_messages(uid, cid, [{
        "role": "model", "text": out["reply"], "at": db.now(), "note": _note(out["action"]),
        "action": out["action"], "tools": out["tools"]}])
    _safe(db.log_activity, uid, "agent_message", {"conversation_id": str(cid), "tools": [c["tool"] for c in out["tools"]]})
    return {"reply": out["reply"], "action": out["action"], "conversation_id": str(cid)}


@app.get("/api/chats")
def chats(user: dict = Depends(auth.current_user)):
    return db.list_conversations(user["_id"])


@app.get("/api/chats/{conv_id}")
def chat(conv_id: str, user: dict = Depends(auth.current_user)):
    conv = db.get_conversation(user["_id"], conv_id)
    if not conv:
        raise HTTPException(404, "Chat not found.")
    return {"id": str(conv["_id"]), "title": conv["title"], "messages": [
        {"role": m["role"], "text": m["text"], "note": m.get("note", ""), "at": m["at"].isoformat()} for m in conv["messages"]]}


@app.delete("/api/chats/{conv_id}")
def delete_chat(conv_id: str, user: dict = Depends(auth.current_user)):
    if not db.delete_conversation(user["_id"], conv_id):
        raise HTTPException(404, "Chat not found.")
    return {"ok": True}


# ---------------- quizzes ----------------
class QuizIn(BaseModel):
    mode: str = "current"
    subjects: list[str] = []
    years: list[int] = []
    calibrate: bool = True
    period: str = "month"
    start: str | None = None
    end: str | None = None
    questions: int = 10
    types: list[str] = []
    topics: list[str] = []
    difficulty: str = "upsc"
    duration: int | None = None


class SubmitIn(BaseModel):
    attempt_id: str
    answers: list[int | None] = Field(default_factory=list, max_length=60)


class ScheduleIn(BaseModel):
    cadences: dict = {}
    types: list[str] = []
    topics: list[str] = []
    difficulty: str = "upsc"


def _quiz_or_404(user, qid: str) -> dict:
    doc = quiz.get(user["_id"], qid)
    if not doc:
        raise HTTPException(404, "Quiz not found.")
    return doc


@app.get("/api/quiz/options")
def quiz_options(user: dict = Depends(auth.current_user)):
    return {"periods": [{"id": k, "days": v[0], "label": v[1]} for k, v in quiz.PERIODS.items()],
            "types": [{"id": k, "label": v} for k, v in quiz.TYPES.items()],
            "difficulty": [{"id": k, "label": v.split(":")[0]} for k, v in quiz.DIFFICULTY.items()],
            "topics": [{"id": k, "label": v[0]} for k, v in quiz.TOPICS.items()], "today": quiz.today().isoformat(),
            "modes": [{"id": k, "label": v} for k, v in quiz.MODES.items()],
            "subjects": [{"id": k, "label": v} for k, v in quiz.SUBJECT_LABELS.items() if k in quiz.STATIC_TOPICS or k == "budget"],
            "pyq_subjects": [{"id": k, "label": v} for k, v in pyq.SUBJECTS.items()],
            "pyq_years": [y["year"] for y in pyq.status()["years"]]}


@app.post("/api/quizzes")
def quiz_create(body: QuizIn, user: dict = Depends(auth.current_user)):
    try:
        qid = quiz.create(user["_id"], body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _safe(db.log_activity, user["_id"], "quiz_created", {"quiz_id": str(qid), "period": body.period, "questions": body.questions})
    return {"id": str(qid)}


@app.get("/api/quizzes")
def quiz_list(user: dict = Depends(auth.current_user)):
    return quiz.list_for(user["_id"])


@app.get("/api/quizzes/{qid}")
def quiz_get(qid: str, user: dict = Depends(auth.current_user)):
    return quiz.public(_quiz_or_404(user, qid))            # never includes answers


@app.post("/api/quizzes/{qid}/start")
def quiz_start(qid: str, user: dict = Depends(auth.current_user)):
    doc = _quiz_or_404(user, qid)
    if doc["status"] != "ready":
        raise HTTPException(409, "This quiz isn't ready yet.")
    return {**quiz.start_attempt(user["_id"], doc), "quiz": quiz.public(doc)}


@app.post("/api/quizzes/{qid}/submit")
def quiz_submit(qid: str, body: SubmitIn, user: dict = Depends(auth.current_user)):
    doc = _quiz_or_404(user, qid)
    try:
        r = quiz.submit(user["_id"], doc, body.attempt_id, body.answers)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _safe(db.log_activity, user["_id"], "quiz_submitted", {"quiz_id": qid, "title": doc["title"], "percent": r["score"]["percent"]})
    return r


@app.get("/api/quizzes/{qid}/review")
def quiz_review(qid: str, user: dict = Depends(auth.current_user)):
    r = quiz.last_review(user["_id"], _quiz_or_404(user, qid))
    if not r:
        raise HTTPException(404, "You haven't submitted this quiz yet.")
    return r


@app.delete("/api/quizzes/{qid}")
def quiz_delete(qid: str, user: dict = Depends(auth.current_user)):
    quiz.delete(user["_id"], _quiz_or_404(user, qid))
    return {"ok": True}


@app.get("/api/quiz-schedule")
def schedule_get(user: dict = Depends(auth.current_user)):
    return quiz.get_schedule(user["_id"])


@app.put("/api/quiz-schedule")
def schedule_put(body: ScheduleIn, user: dict = Depends(auth.current_user)):
    try:
        return quiz.save_schedule(user["_id"], body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/assets/{name}")
def asset(name: str, user: dict = Depends(auth.current_user)):
    if name not in ("quiz.js", "quiz.css", "toast.js", "keywords.js", "study.js"):
        raise HTTPException(404)
    return FileResponse(STATIC / name, headers={"Cache-Control": "no-store"})


# ---------------- history ----------------
@app.get("/api/history/activity")
def history_activity(user: dict = Depends(auth.current_user)):
    return db.recent_activity(user["_id"])


@app.get("/api/history/articles")
def history_articles(opened: bool = False, user: dict = Depends(auth.current_user)):
    return db.user_article_list(user["_id"], opened)
