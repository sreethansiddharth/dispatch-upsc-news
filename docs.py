"""Official economy documents for UPSC: the Union Budget ("Key Features of Budget") and the Economic Survey chapters,
straight from indiabudget.gov.in. Each PDF's text is extracted (they are text PDFs) and Gemini writes UPSC notes from that
text only. Shown as the "Budget & Survey" desk on the UPSC Desk and usable as a quiz subject. Built once in the
background and cached in MongoDB (collection documents); rebuilt when the site publishes a new year.
"""
import io
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from google.genai import types
from pydantic import BaseModel, Field

import db
import news_agent

SITE = "https://www.indiabudget.gov.in/"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
CACHE = Path("data/docs")
CACHE.mkdir(parents=True, exist_ok=True)
MAX_CHAPTERS = 16
_state = {"running": False, "step": "", "error": None}
_lock = threading.Lock()


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
        return r.read()


def catalogue() -> list[dict]:
    """The current Budget highlights + Economic Survey chapter PDFs listed on indiabudget.gov.in."""
    home = _get(SITE).decode("utf-8", "ignore")
    years = re.findall(r"Budget\s*(20\d\d-\d\d)", home)
    budget_year = max(years) if years else ""
    out = [{"kind": "budget", "url": SITE + "doc/bh1.pdf", "label": f"Union Budget {budget_year}".strip(), "order": 0}]
    es = _get(SITE + "economicsurvey/").decode("utf-8", "ignore")
    sy = re.findall(r"Economic Survey\s*(20\d\d-\d\d)", es)
    survey_year = max(sy) if sy else ""
    chapters = sorted(set(re.findall(r'href="(doc/eschapter/echap(\d+)\.pdf)"', es)), key=lambda x: int(x[1]))
    for href, n in chapters[:MAX_CHAPTERS]:
        out.append({"kind": "survey", "url": SITE + "economicsurvey/" + href, "label": f"Economic Survey {survey_year}".strip(),
                    "order": int(n)})
    return out


def _text(url: str, limit: int = 60000) -> str:
    from pypdf import PdfReader
    name = CACHE / re.sub(r"[^A-Za-z0-9]+", "_", url.split("indiabudget.gov.in/")[-1])
    if not name.exists():
        name.write_bytes(_get(url))
    r = PdfReader(io.BytesIO(name.read_bytes()))
    parts, size = [], 0
    for p in r.pages:
        t = p.extract_text() or ""
        parts.append(t)
        size += len(t)
        if size > limit:
            break
    return re.sub(r"[ \t]+", " ", "\n".join(parts))[:limit]


class DocNote(BaseModel):
    title: str = Field(description="the document/chapter title, e.g. 'Monetary Management and Financial Intermediation'")
    summary: str = Field(description="5-7 plain-English sentences summarising the document")
    key_points: list[str] = Field(description="5-8 key announcements, findings or policy directions")
    key_numbers: list[str] = Field(description="up to 8 important figures as 'what: value' (only figures stated in the text)")
    prelims_facts: list[str] = Field(description="up to 8 crisp facts an aspirant could be asked in Prelims (schemes, targets, bodies, numbers)")
    mains_angle: str = Field(description="2 sentences: themes/arguments for GS-III or Essay answers")
    topics: list[str] = Field(description="3-5 syllabus topics/keywords")
    vocabulary: list[news_agent.Word] = Field(description="2-4 useful economic terms from the text")


def _summarise(entry: dict) -> dict | None:
    text = _text(entry["url"])
    if len(text) < 1500:
        return None
    r = news_agent.generate(
        f"These are official Government of India pages ({entry['label']}). Write UPSC notes from THIS TEXT ONLY — never add outside "
        "facts or numbers.\n\n" + text,
        types.GenerateContentConfig(response_mime_type="application/json", response_schema=DocNote, max_output_tokens=12000), timeout=120)
    if not r.text:
        return None
    n = DocNote.model_validate_json(r.text)
    tags = ["GS3 · Economy"] + (["Essay"] if entry["kind"] == "survey" else [])
    title = f"{entry['label']} · {n.title.strip()}" if entry["kind"] == "survey" else f"{entry['label']} · Key features"
    return {"_id": entry["url"], "kind": entry["kind"], "order": entry["order"], "label": entry["label"], "title": title,
            "url": entry["url"], "text_excerpt": text[:6000], "built": db.now(),
            "ai": {"summary": n.summary, "key_points": n.key_points[:8], "tags": tags, "vocabulary": [v.model_dump() for v in n.vocabulary[:4]],
                   "upsc": {"topics": n.topics[:5], "prelims_facts": (n.key_numbers[:8] + n.prelims_facts[:8])[:12],
                            "mains_angle": n.mains_angle, "relevance": "high"}}}


def build(force: bool = False) -> bool:
    with _lock:
        if _state["running"]:
            return False
        _state.update(running=True, error=None, step="Reading indiabudget.gov.in…")

    def job():
        try:
            col = db.database().documents
            cat = catalogue()
            todo = [e for e in cat if force or not col.find_one({"_id": e["url"], "label": e["label"]}, {"_id": 1})]
            for i, e in enumerate(todo, 1):
                _state["step"] = f"Summarising {e['label']} ({i}/{len(todo)})…"
                try:
                    doc = _summarise(e)
                    if doc:
                        col.replace_one({"_id": doc["_id"]}, doc, upsert=True)
                except Exception as ex:  # noqa: BLE001 - keep going with the other chapters
                    print(f"[docs] {e['url']}: {ex}")
                time.sleep(1)
            current = {e["url"] for e in cat}
            col.delete_many({"_id": {"$nin": list(current)}})          # drop last year's documents
            _state["step"] = "Done"
        except Exception as ex:  # noqa: BLE001
            _state["error"] = str(ex)[:300]
            print(f"[docs] build failed: {ex}")
        finally:
            _state["running"] = False
    threading.Thread(target=job, daemon=True).start()
    return True


def items() -> list[dict]:
    """Documents as UPSC-desk cards (already summarised, so they need no AI step when shown)."""
    rows = list(db.database().documents.find({}, {"text_excerpt": 0}).sort([("kind", 1), ("order", 1)]))
    out = []
    for i, d in enumerate(rows):
        out.append({"id": i, "desk": "docs", "title": d["title"], "source": d["label"], "section": "Budget" if d["kind"] == "budget" else "Economic Survey",
                    "url": d["url"], "published": d["built"].isoformat(), "blurb": d["ai"]["summary"][:300], "related": [],
                    "level": "upsc", "full_text": True, "ai": d["ai"]})
    return out


def pool_sources() -> list[dict]:
    """Reference texts for quizzes on the Budget & Economic Survey (the original document text plus its notes)."""
    out = []
    for d in db.database().documents.find({}):
        facts = "; ".join(d["ai"]["upsc"].get("prelims_facts", []))
        out.append({"date": "", "source": d["label"], "title": d["title"], "url": d["url"], "trusted": True, "subject": "budget",
                    "text": (d["ai"]["summary"] + " Facts: " + facts + " Text: " + d.get("text_excerpt", ""))[:3500]})
    return out


def status() -> dict:
    try:
        n = db.database().documents.count_documents({})
    except Exception:  # noqa: BLE001
        n = 0
    return {"documents": n, **_state}
