"""PYQ bank: REAL UPSC Civil Services (Preliminary) General Studies Paper-I questions, from the official papers that UPSC
publishes on upsc.gov.in (previous-exam-details). The papers are scanned, so Gemini transcribes them (English only).

Answers: UPSC's official answer keys are only online for a limited time and are not currently downloadable, so each
answer is DERIVED BY AI and labelled as such. Two different models answer independently; when they agree the answer is
marked "AI · 2 models agree", otherwise "AI · uncertain". If you have the official key, import it (import_key) and those
answers replace the AI ones ("Official UPSC key").

The bank also calibrates the generated quizzes: real questions are used as style examples, and the subject mix of the
real papers is used as the topic weightage.
"""
import json
import random
import re
import threading
import time
import urllib.request
from pathlib import Path

from google.genai import types
from pydantic import BaseModel, Field

import db
import news_agent

DATA = Path("data/pyq")
DATA.mkdir(parents=True, exist_ok=True)
INDEX_URL = "https://upsc.gov.in/previous-exam-details/"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
SUBJECTS = {
    "polity": "Indian Polity", "history": "History & Culture", "geography": "Geography", "economy": "Economy",
    "environment": "Environment & Ecology", "science": "Science & Technology", "current": "International Relations & Current Affairs",
}
OCR_MODELS = ["gemini-3.5-flash", "gemini-flash-latest", "gemini-3.5-flash-lite"]
ANSWER_MODELS = (["gemini-3.5-flash", "gemini-flash-latest"], ["gemini-pro-latest", "gemini-3.1-pro-preview", "gemini-3.5-flash"])

_state = {"running": False, "step": "", "error": None, "done": []}
_lock = threading.Lock()


def _col():
    c = db.database().pyq_questions
    c.create_index([("year", 1), ("number", 1)], unique=True)
    return c


# ---------------- 1. find + download the official papers ----------------
def official_papers() -> list[dict]:
    """[{year, title, url}] for every CSE Prelims GS Paper-I question paper listed on upsc.gov.in."""
    with urllib.request.urlopen(urllib.request.Request(INDEX_URL, headers=UA), timeout=60) as r:
        txt = r.read().decode("utf-8", "ignore").replace('\\"', '"').replace("\\/", "/")
    out = []
    for m in re.finditer(r'"label":"Civil Services \(Preliminary\) Examination, (\d{4})"', txt):
        seg = txt[m.start(): txt.find('"label":"', m.start() + 20)]
        qp = re.search(r'"type":"Question Paper","slug":"[^"]+","items":\[(.*?)\]\}', seg)
        if not qp:
            continue
        for title, url in re.findall(r'"title":"([^"]+)".*?"url":"([^"]+)"', qp.group(1)):
            if re.search(r"Paper\s*-\s*I\s*$", title.strip()) and url.startswith("http"):
                out.append({"year": int(m.group(1)), "title": f"UPSC CSE Prelims {m.group(1)} · GS Paper I", "url": url})
    return sorted(out, key=lambda x: -x["year"])


def _download(paper: dict) -> Path:
    path = DATA / f"{paper['year']}_gs1.pdf"
    if not path.exists() or path.stat().st_size < 100_000:
        with urllib.request.urlopen(urllib.request.Request(paper["url"], headers=UA), timeout=300) as r:
            path.write_bytes(r.read())
    return path


# ---------------- 2. transcribe ----------------
class RawQ(BaseModel):
    number: int
    question: str = Field(description="English question stem only, exactly as printed")
    statements: list[str] = Field(description="numbered statements / list items / pairs / table rows, in English, if any")
    tail: str = Field(description="closing line such as 'Which of the statements given above is/are correct?', or empty")
    options: list[str] = Field(description="the four options (a)-(d) in English, without the letters")


class RawQs(BaseModel):
    questions: list[RawQ]


def _gen(models: list[str], contents, config):
    last = None
    for m in models:
        for attempt in range(2):
            try:
                return news_agent.get_client().models.generate_content(model=m, contents=contents, config=config)
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(3 + attempt * 4)
    raise last


def _transcribe(pdf: Path) -> list[dict]:
    c = news_agent.get_client()
    f = c.files.upload(file=str(pdf))
    while getattr(f.state, "name", str(f.state)) == "PROCESSING":
        time.sleep(3)
        f = c.files.get(name=f.name)
    out = {}
    cfg = types.GenerateContentConfig(response_mime_type="application/json", response_schema=RawQs, max_output_tokens=40000,
                                      http_options=types.HttpOptions(timeout=180_000, retry_options=types.HttpRetryOptions(attempts=1)))

    def read_range(lo: int, hi: int, depth: int = 0):
        """Transcribe questions lo..hi; an empty/blocked reply is retried as two smaller ranges."""
        r = None
        try:
            r = _gen(OCR_MODELS, [f, f"This is a scanned bilingual (Hindi/English) UPSC question paper. Transcribe questions {lo} to {hi} "
                                     "in ENGLISH only, exactly as printed, including every statement/pair/row. Do not answer them."], cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[pyq] OCR {lo}-{hi} failed: {e}")
        got = 0
        if r is not None and r.text:
            for q in RawQs.model_validate_json(r.text).questions:
                if lo <= q.number <= hi and len(q.options) == 4 and q.question.strip():
                    out[q.number] = q.model_dump()
                    got += 1
        missing = [n for n in range(lo, hi + 1) if n not in out]
        if missing and depth < 2 and hi > lo:
            mid = (lo + hi) // 2
            if any(n <= mid for n in missing):
                read_range(lo, mid, depth + 1)
            if any(n > mid for n in missing):
                read_range(mid + 1, hi, depth + 1)

    for lo in (1, 26, 51, 76):
        read_range(lo, lo + 24)
    try:
        c.files.delete(name=f.name)
    except Exception:  # noqa: BLE001
        pass
    return [out[k] for k in sorted(out)]


# ---------------- 3. subject + AI answers (two independent models) ----------------
class Ans(BaseModel):
    number: int
    answer: str = Field(description="a, b, c or d")
    subject: str = Field(description="one of: " + ", ".join(SUBJECTS))
    explanation: str = Field(description="2-4 sentences explaining why that option is correct")


class Answers(BaseModel):
    answers: list[Ans]


def _render(q: dict) -> str:
    s = f"Q{q['number']}. {q['question']}\n" + "".join(f"  {i + 1}. {x}\n" for i, x in enumerate(q["statements"]))
    return s + (f"  {q['tail']}\n" if q["tail"] else "") + "".join(f"  ({'abcd'[i]}) {o}\n" for i, o in enumerate(q["options"]))


def _answer(qs: list[dict], models: list[str]) -> dict[int, Ans]:
    cfg = types.GenerateContentConfig(response_mime_type="application/json", response_schema=Answers, max_output_tokens=30000,
                                      thinking_config=types.ThinkingConfig(thinking_level="high"),
                                      http_options=types.HttpOptions(timeout=240_000, retry_options=types.HttpRetryOptions(attempts=1)))
    r = _gen(models, "You are an expert on the UPSC Civil Services Preliminary exam. Answer each question with the single correct "
                     "option, as of the exam date, and classify its subject.\n\n" + "\n".join(_render(q) for q in qs), cfg)
    return {a.number: a for a in Answers.model_validate_json(r.text).answers if a.answer.lower() in ("a", "b", "c", "d")}


def _process(paper: dict):
    year = paper["year"]
    _state["step"] = f"{year}: downloading the official paper…"
    pdf = _download(paper)
    _state["step"] = f"{year}: transcribing 100 questions from the scanned paper…"
    raw = _transcribe(pdf)
    rows = []
    for i in range(0, len(raw), 25):
        chunk = raw[i:i + 25]
        _state["step"] = f"{year}: answering questions {chunk[0]['number']}–{chunk[-1]['number']} with two models…"
        a1 = _answer(chunk, ANSWER_MODELS[0])
        try:
            a2 = _answer(chunk, ANSWER_MODELS[1])
        except Exception as e:  # noqa: BLE001 - a second opinion is best-effort
            print(f"[pyq] second model failed: {e}")
            a2 = {}
        for q in chunk:
            x, y = a1.get(q["number"]), a2.get(q["number"])
            if not x and not y:
                continue
            main = x or y
            agree = bool(x and y and x.answer.lower() == y.answer.lower())
            rows.append({**q, "year": year, "paper": "GS Paper I", "paper_url": paper["url"], "title": paper["title"],
                         "subject": main.subject if main.subject in SUBJECTS else "current",
                         "answer": "abcd".index(main.answer.lower()), "explanation": main.explanation,
                         "answer_source": "ai_agree" if agree else "ai_uncertain",
                         "alt_answer": None if agree or not (x and y) else "abcd".index(y.answer.lower())})
    col = _col()
    for r in rows:
        prev = col.find_one({"year": r["year"], "number": r["number"]}, {"answer_source": 1, "answer": 1})
        if prev and prev.get("answer_source") == "official":      # never overwrite an imported official answer
            r["answer_source"], r["answer"] = "official", prev["answer"]
        col.update_one({"year": r["year"], "number": r["number"]}, {"$set": r}, upsert=True)
    return len(rows)


def build(years: list[int] | None = None):
    """Background job: fetch, transcribe and answer the official papers (a few minutes per paper)."""
    with _lock:
        if _state["running"]:
            return False
        _state.update(running=True, error=None, done=[], step="Finding the official papers on upsc.gov.in…")

    def job():
        try:
            papers = [p for p in official_papers() if not years or p["year"] in years]
            if not papers:
                raise RuntimeError("No Civil Services (Preliminary) GS Paper-I files were found on upsc.gov.in.")
            errors = []
            for p in papers:
                try:
                    n = _process(p)
                    _state["done"].append({"year": p["year"], "questions": n})
                except Exception as e:  # noqa: BLE001 - one paper failing must not stop the others
                    print(f"[pyq] {p['year']} failed: {e}")
                    errors.append(f"{p['year']}: {str(e)[:120]}")
            _state["step"] = "Done"
            if errors:
                _state["error"] = "; ".join(errors)
        except Exception as e:  # noqa: BLE001
            print(f"[pyq] build failed: {e}")
            _state["error"] = str(e)[:300]
        finally:
            _state["running"] = False
    threading.Thread(target=job, daemon=True).start()
    return True


def status() -> dict:
    try:
        rows = list(_col().aggregate([{"$group": {"_id": {"y": "$year", "s": "$answer_source"}, "n": {"$sum": 1}}}]))
    except Exception:  # noqa: BLE001
        rows = []
    years = {}
    for r in rows:
        y = years.setdefault(r["_id"]["y"], {"year": r["_id"]["y"], "questions": 0, "official": 0, "ai_agree": 0, "ai_uncertain": 0})
        y["questions"] += r["n"]
        y[r["_id"]["s"]] = y.get(r["_id"]["s"], 0) + r["n"]
    return {"years": sorted(years.values(), key=lambda x: -x["year"]), "building": dict(_state), "subjects": SUBJECTS,
            "weightage": weightage()}


def weightage() -> dict[str, float]:
    """Share of each subject in the real GS-I papers (used to calibrate generated quizzes)."""
    try:
        rows = list(_col().aggregate([{"$group": {"_id": "$subject", "n": {"$sum": 1}}}]))
    except Exception:  # noqa: BLE001
        return {}
    total = sum(r["n"] for r in rows) or 1
    return {r["_id"]: round(r["n"] / total, 3) for r in rows if r["_id"] in SUBJECTS}


def examples(k: int = 3) -> list[str]:
    """A few real questions, rendered, to show the generator the genuine UPSC style."""
    try:
        rows = list(_col().aggregate([{"$sample": {"size": k}}]))
    except Exception:  # noqa: BLE001
        return []
    return [_render(r) for r in rows]


def sample(n: int, years: list[int], subjects: list[str]) -> list[dict]:
    flt = {}
    if years:
        flt["year"] = {"$in": years}
    if subjects:
        flt["subject"] = {"$in": subjects}
    rows = list(_col().find(flt))
    random.shuffle(rows)
    return rows[:n]


LABEL = {"official": "Official UPSC answer key", "ai_agree": "AI-derived answer (two models agree) — not the official key",
         "ai_uncertain": "AI-derived answer (models disagreed — treat with caution) — not the official key"}


def import_key(year: int, text: str) -> int:
    """Import an official answer key: lines like '1 a', '1-A', '1: (c)'. Returns how many answers were updated."""
    pairs = re.findall(r"(\d{1,3})\s*[\.\-:)\s]\s*\(?([a-dA-D])\)?", text)
    col, n = _col(), 0
    for num, letter in pairs:
        res = col.update_one({"year": int(year), "number": int(num)},
                             {"$set": {"answer": "abcd".index(letter.lower()), "answer_source": "official", "alt_answer": None}})
        n += res.modified_count
    return n


def as_quiz_questions(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({"type": "pyq", "question": r["question"], "statements": r.get("statements", []), "tail": r.get("tail", ""),
                    "options": r["options"], "answer": r["answer"], "topic": SUBJECTS.get(r.get("subject"), "Current Affairs"),
                    "explanation": r.get("explanation", ""), "answer_note": LABEL.get(r.get("answer_source"), ""),
                    "sources": [{"title": f"{r['title']} · Question {r['number']}", "source": "UPSC (official paper)",
                                 "url": r.get("paper_url", ""), "date": f"{r['year']}-06-01"}]})
    return out


def has_bank() -> bool:
    try:
        return _col().estimated_document_count() > 0
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":                     # python pyq.py [years...]  -> builds the bank in the foreground
    import sys
    import app  # noqa: F401  (loads .env)
    build([int(y) for y in sys.argv[1:]] or None)
    while _state["running"]:
        print(_state["step"]); time.sleep(15)
    print(json.dumps(status(), default=str, indent=1))
