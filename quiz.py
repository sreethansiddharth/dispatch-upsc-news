"""Quiz agent: UPSC-level current-affairs / GK quizzes built from REAL, dated news.

Pipeline (runs in the background, one quiz at a time):
  1. gather  - real headlines for the chosen period: dated Google News searches (India edition) spread across the whole
               timeline and the chosen topics, plus stored articles (with full-text summaries/Prelims facts) from MongoDB.
  2. write   - Gemini writes questions using ONLY those sources; every question cites the source ids it came from.
               For statement / match / true-false questions the model only says which statements are true and the
               server builds the options and the answer key itself, so the key always matches the facts given.
  3. check   - a separate Gemini pass fact-checks every question against its sources and drops any that are
               unsupported, ambiguous or duplicates.
Attempts are timed and graded server-side; answers are never sent to the browser before you submit.
"""
import math
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from bson import ObjectId
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

import db
import docs
import news_agent
import pyq
import upsc
import wiki

# ---------------- options ----------------
PERIODS = {"week": (7, "Weekly"), "month": (30, "Monthly"), "2m": (60, "2-month"), "3m": (91, "3-month"),
           "6m": (182, "6-month"), "1y": (365, "Yearly")}
TYPES = {"mcq": "Single-answer MCQ", "statements": "Statement-based (UPSC style)", "match": "Match the pairs",
         "true_false": "True / False"}
DIFFICULTY = {
    "easy": "Easy: direct recall of the main fact in the news.",
    "moderate": "Moderate: needs a precise detail (number, place, organisation) or linking two facts.",
    "upsc": "UPSC Prelims level: precise details, close distractors and statement-based traps, like the real paper.",
}
# topic id -> (label, Google News queries used to find real events of that kind)
TOPICS = {
    "polity": ("Polity & Governance", ["Parliament passes bill India", "Supreme Court verdict India", "Election Commission of India", "Constitution amendment India"]),
    "economy": ("Economy", ["RBI repo rate monetary policy", "India GDP growth data", "Union Budget India", "GST Council decision"]),
    "ir": ("International Relations", ["India signs agreement", "India bilateral summit visit", "India MoU signed countries", "India United Nations"]),
    "environment": ("Environment & Ecology", ["Ramsar site India", "tiger reserve India", "India climate COP", "new species discovered India"]),
    "scitech": ("Science & Technology", ["ISRO launch mission", "DRDO successfully tests", "India AI mission", "India semiconductor"]),
    "schemes": ("Schemes & Policies", ["government scheme launched India", "Union Cabinet approves", "PIB new initiative launched ministry"]),
    "defence": ("Defence & Security", ["Indian Army joint military exercise", "Indian Navy commissions", "India defence deal acquisition"]),
    "reports": ("Reports & Indices", ["India ranks index report", "India rank global index released", "report released India survey data"]),
    "persons": ("Awards, Sports & Persons", ["award conferred India", "appointed new chief India", "India wins gold championship"]),
    "culture": ("History, Art & Culture", ["UNESCO heritage India", "GI tag India", "Ministry of Culture festival India"]),
}
CADENCES = list(PERIODS)        # schedulable: week, month, 2m, 3m, 6m, 1y
SUBJECT_LABELS = {**pyq.SUBJECTS, "budget": "Budget & Economic Survey"}
MODES = {"current": "Current affairs", "linked": "Current affairs + static concepts", "static": "Static GK",
         "pyq": "Previous-year UPSC questions", "weak": "My weak areas"}
# static syllabus topics (Wikipedia article titles), keyed by the PYQ subject ids so progress and weightage line up
STATIC_TOPICS = {
    "polity": ["Fundamental rights in India", "Directive Principles", "Fundamental Duties", "Parliament of India", "President of India",
               "Governor (India)", "Supreme Court of India", "Emergency provisions in the Constitution of India", "Panchayati raj in India",
               "Election Commission of India", "Comptroller and Auditor General of India", "Finance Commission", "Tenth Schedule to the Constitution of India",
               "Writ", "Basic structure doctrine", "Rajya Sabha", "Attorney General of India", "Inter-State Council"],
    "history": ["Indus Valley Civilisation", "Maurya Empire", "Gupta Empire", "Chola dynasty", "Delhi Sultanate", "Mughal Empire",
                "Bhakti movement", "Indian National Congress", "Non-cooperation movement", "Quit India Movement", "Indian Rebellion of 1857",
                "Government of India Act 1935", "Buddhism", "Jainism", "Vijayanagara Empire", "Indian classical dance", "Sangam literature", "Permanent Settlement"],
    "geography": ["Monsoon of South Asia", "Himalayas", "Western Ghats", "Ganges", "Brahmaputra River", "Godavari River", "Deccan Plateau",
                  "Thar Desert", "El Niño–Southern Oscillation", "Plate tectonics", "Ocean current", "Climate of India", "Coral reef",
                  "Jet stream", "Laterite", "Tropical cyclone", "Western Disturbance", "Andaman and Nicobar Islands"],
    "economy": ["Reserve Bank of India", "Monetary policy of India", "Goods and Services Tax (India)", "Fiscal deficit", "Inflation",
                "Balance of payments", "Gross domestic product", "Repurchase agreement", "Non-performing asset", "Securities and Exchange Board of India",
                "NITI Aayog", "Foreign direct investment in India", "Union budget of India", "Current account", "Minimum support price (India)",
                "Priority sector lending", "Small finance bank", "Purchasing power parity"],
    "environment": ["Ramsar Convention", "Project Tiger", "Convention on Biological Diversity", "United Nations Framework Convention on Climate Change",
                    "Paris Agreement", "IUCN Red List", "Montreal Protocol", "Wildlife Protection Act, 1972", "Biosphere reserves of India",
                    "Mangrove", "Ozone depletion", "Carbon credit", "Kyoto Protocol", "CITES", "Eutrophication", "Biodiversity hotspot",
                    "National Green Tribunal", "Cartagena Protocol on Biosafety"],
    "science": ["Indian Space Research Organisation", "Chandrayaan-3", "Polar Satellite Launch Vehicle", "CRISPR gene editing", "Nuclear power in India",
                "Vaccine", "Semiconductor", "Artificial intelligence", "Blockchain", "5G", "Graphene", "Antimicrobial resistance",
                "Whole genome sequencing", "Gaganyaan", "Aditya-L1", "Quantum computing", "Lithium-ion battery", "Monoclonal antibody"],
}
TRUSTED = ("pib", "press information bureau", "dd news", "news on air", "all india radio", "the hindu", "indian express",
           "ministry", "mea", "hindustan times", "times of india", "mint", "business standard", "economic times", "pti",
           "ndtv", "india today", "the print", "down to earth", "reuters", "bbc", "deccan herald", "the wire", "scroll")
SKIP_SOURCE = re.compile(r"current affairs|quiz|mcq|gk today|testbook|adda247|byju|jagran josh", re.I)

_worker = ThreadPoolExecutor(1)      # one quiz generated at a time keeps the free Gemini tier happy
_indexes_done = False


def _col(name: str):
    global _indexes_done
    d = db.database()
    if not _indexes_done:
        d.quizzes.create_index([("user_id", 1), ("created_at", -1)])
        d.quiz_attempts.create_index([("quiz_id", 1), ("user_id", 1)])
        d.quiz_schedules.create_index("user_id", unique=True)
        _indexes_done = True
    return d[name]


def today() -> date:
    return datetime.now(news_agent.TZ).date()


def fmt(d: date) -> str:
    return f"{d.day} {d.strftime('%b %Y')}"


# ---------------- validation ----------------
def validate(p: dict) -> dict:
    mode = p.get("mode") or "current"
    if mode not in MODES:
        raise ValueError("Unknown quiz mode.")
    period = p.get("period", "month") if mode not in ("static", "pyq") else "month"
    if period == "custom":
        try:
            start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Choose a valid start and end date.") from None
        if end > today():
            raise ValueError("The end date can't be in the future.")
        if start > end:
            raise ValueError("The start date must be before the end date.")
        if (end - start).days > 366:
            raise ValueError("A custom range can be at most one year.")
    elif period in PERIODS:
        end = today()
        start = end - timedelta(days=PERIODS[period][0] - 1)
    else:
        raise ValueError("Unknown timeline.")
    n = int(p.get("questions", 10))
    if not 5 <= n <= (100 if mode == "pyq" else 50):
        raise ValueError(f"Choose between 5 and {100 if mode == 'pyq' else 50} questions.")
    qtypes = [t for t in p.get("types") or ["mcq", "statements"] if t in TYPES]
    if not qtypes:
        raise ValueError("Pick at least one question type.")
    topics = [t for t in p.get("topics") or list(TOPICS) if t in TOPICS] or list(TOPICS)
    subjects = [x for x in p.get("subjects") or [] if x in SUBJECT_LABELS]
    years = sorted({int(y) for y in p.get("years") or [] if str(y).isdigit()}, reverse=True)
    if mode == "static":
        topics, subjects = [], [x for x in subjects if x in STATIC_TOPICS or x == "budget"] or list(STATIC_TOPICS)
    elif mode in ("current", "linked"):
        subjects = []
    elif mode == "weak":
        topics = [t for t in p.get("topics") or [] if t in TOPICS]
        subjects = [x for x in subjects if x in STATIC_TOPICS or x == "budget"]
        if not topics and not subjects:
            raise ValueError("No weak areas found yet.")
    elif mode == "pyq":
        topics = []
    difficulty = p.get("difficulty", "upsc")
    if difficulty not in DIFFICULTY:
        difficulty = "upsc"
    duration = p.get("duration")
    duration = round(n * 1.2) if duration in (None, "") else int(duration)
    if not 0 <= duration <= 240:
        raise ValueError("Duration must be 0 (no limit) to 240 minutes.")
    return {"mode": mode, "period": period, "start": start.isoformat(), "end": end.isoformat(), "questions": n, "types": qtypes,
            "topics": topics, "subjects": subjects, "years": years, "calibrate": p.get("calibrate", True) is not False,
            "difficulty": difficulty, "duration": duration}


def title_for(p: dict) -> str:
    mode = p.get("mode", "current")
    subj = ", ".join(SUBJECT_LABELS[x].split(" & ")[0] for x in p.get("subjects", [])[:3]) + ("…" if len(p.get("subjects", [])) > 3 else "")
    if mode == "static":
        return f"Static GK quiz · {subj or 'All subjects'}"
    if mode == "pyq":
        yrs = p.get("years") or []
        return f"PYQ practice · {'UPSC ' + '/'.join(map(str, yrs)) if yrs else 'UPSC Prelims'}" + (f" · {subj}" if subj else "")
    label = PERIODS[p["period"]][1] if p["period"] in PERIODS else "Custom"
    s, e = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
    if mode == "weak":
        return f"Weak-area practice · {fmt(s)} – {fmt(e)}"
    return f"{label} GK quiz{' + concepts' if mode == 'linked' else ''} · {fmt(s)} – {fmt(e)}"


# ---------------- 1. gather real news ----------------
def _windows(start: date, end: date) -> list[tuple[date, date]]:
    days = (end - start).days + 1
    n = min(12, max(1, days if days <= 7 else math.ceil(days / 7) if days <= 42 else 12))
    step = days / n
    out = []
    for i in range(n):
        a = start + timedelta(days=round(i * step))
        b = start + timedelta(days=round((i + 1) * step) - 1)
        out.append((a, max(a, b)))
    return out


def _trusted(src: str) -> bool:
    s = src.lower()
    return any(t in s for t in TRUSTED)


def _search_window(job) -> list[dict]:
    query, a, b = job
    try:
        found = news_agent.search(f"{query} after:{a} before:{b + timedelta(days=1)}", "IN", limit=100)
    except Exception:  # noqa: BLE001
        return []
    keep = []
    for it in found:
        d = news_agent.local_date(it["published"])
        if d and a <= d <= b and not SKIP_SOURCE.search(it["source"] + " " + it["title"]):
            keep.append({"date": d.isoformat(), "source": it["source"], "title": it["title"], "url": it["url"],
                         "text": " | ".join(it.get("related") or [])[:400], "trusted": _trusted(it["source"])})
    keep.sort(key=lambda x: not x["trusted"])        # official / reputable outlets first
    return keep[:6]


def gather(p: dict, progress=lambda msg: None) -> list[dict]:
    start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
    queries = [q for t in p["topics"] for q in TOPICS[t][1]]
    random.shuffle(queries)
    wins = _windows(start, end)
    per = max(2, min(5, math.ceil(34 / len(wins))))
    jobs, k = [], 0
    for a, b in wins:
        for _ in range(per):
            jobs.append((queries[k % len(queries)], a, b))
            k += 1
    progress(f"Searching real news from {fmt(start)} to {fmt(end)} ({len(jobs)} searches)…")
    with ThreadPoolExecutor(4) as ex:
        found = [x for batch in ex.map(_search_window, jobs) for x in batch]

    pool, seen = [], set()

    def add(item):
        key = re.sub(r"\W+", "", item["title"].lower())[:60]
        if key and key not in seen:
            seen.add(key)
            pool.append(item)

    # stored articles from the period (these have full-text summaries and Prelims facts)
    lo = datetime(start.year, start.month, start.day, tzinfo=news_agent.TZ).astimezone(timezone.utc).isoformat()
    hi = datetime(end.year, end.month, end.day, tzinfo=news_agent.TZ).astimezone(timezone.utc) + timedelta(days=1)
    try:
        for a in db.database().articles.find({"published": {"$gte": lo, "$lt": hi.isoformat()}, "ai.summary": {"$exists": True},
                                              "ai.tags.0": {"$exists": True}}).limit(80):
            ai = a.get("ai") or {}
            facts = (ai.get("upsc") or {}).get("prelims_facts") or []
            d = news_agent.local_date(a.get("published"))
            if d and not SKIP_SOURCE.search(a.get("source", "") + " " + a.get("title", "")):
                add({"date": d.isoformat(), "source": a.get("source", ""), "title": a.get("title", ""), "url": a.get("url", ""),
                     "text": (ai.get("summary", "") + (" Facts: " + "; ".join(facts) if facts else ""))[:900], "trusted": True})
    except Exception:  # noqa: BLE001 - the quiz can still be built from search results
        pass
    # the latest UPSC-desk items if the period reaches the last few days
    if (today() - end).days <= 3:
        try:
            for it in upsc.collect("all", limit=40)["items"]:
                d = news_agent.local_date(it["published"])
                if d and start <= d <= end:
                    add({"date": d.isoformat(), "source": it["source"], "title": it["title"], "url": it["url"],
                         "text": it.get("blurb", "")[:600], "trusted": True})
        except Exception:  # noqa: BLE001
            pass
    for it in found:
        add(it)
    pool = pool[:170]
    pool.sort(key=lambda x: x["date"])
    for i, it in enumerate(pool):
        it["id"] = i
    return pool


def gather_static(p: dict, progress=lambda msg: None) -> list[dict]:
    """Wikipedia reference texts for static syllabus topics, weighted like the real UPSC papers when calibrating."""
    subjects = [x for x in p["subjects"] if x in STATIC_TOPICS]
    extra = []
    if "budget" in p["subjects"]:                       # official Budget / Economic Survey text (docs.py)
        dsrc = docs.pool_sources()
        random.shuffle(dsrc)
        extra = dsrc[:max(4, p["questions"] // 2)]
    if not subjects:
        return extra
    weights = pyq.weightage() if p.get("calibrate") else {}
    w = {x: weights.get(x, 0) or 1 / len(subjects) for x in subjects}
    total = sum(w.values()) or 1
    want = min(sum(len(STATIC_TOPICS[x]) for x in subjects), max(6, math.ceil(p["questions"] * 0.9)))
    picks = []
    for x in subjects:
        k = max(1, round(want * w[x] / total))
        picks += [(x, t) for t in random.sample(STATIC_TOPICS[x], min(k, len(STATIC_TOPICS[x])))]
    progress(f"Reading {len(picks)} reference articles (Wikipedia) on {', '.join(SUBJECT_LABELS[x] for x in subjects)}…")
    with ThreadPoolExecutor(3) as ex:
        pages = list(ex.map(lambda xt: (xt[0], wiki.lookup(xt[1], 3500)), picks))
    return extra + [{"date": "", "source": "Wikipedia", "title": pg["title"], "url": pg["url"], "text": pg["text"], "trusted": True,
                     "subject": x} for x, pg in pages if pg]


class _LinkPick(BaseModel):
    news_id: int
    wiki_query: str = Field(description="English Wikipedia article title for the STATIC concept behind that news")


class _LinkPicks(BaseModel):
    picks: list[_LinkPick]


def gather_linked(news: list[dict], progress=lambda msg: None) -> list[dict]:
    """For a few important news items, fetch the static concept behind each (Wikipedia) so questions can link both."""
    cand = sorted([s for s in news if s.get("trusted") and s.get("date")], key=lambda s: -len(s.get("text") or ""))[:14] or news[:14]
    if not cand:
        return []
    progress("Finding the static concepts behind the news…")
    r = news_agent.generate("You are preparing UPSC Civil Services questions. For each news item that is relevant to the UPSC syllabus "
                            "(Indian polity, governance, economy, international relations involving India, environment, science & technology, "
                            "history & culture, geography), name ONE static syllabus concept behind it (an institution, law, constitutional "
                            "provision, convention, organisation, geographical feature, species, scientific idea) that has its own English "
                            "Wikipedia article. SKIP items that are not syllabus-relevant (entertainment, celebrities, sports results, other "
                            "countries' domestic politics, crime). Generic concepts like 'Literature' or 'Acting' are not acceptable.\n"
                            + "\n".join(_src_line(s) for s in cand),
                            types.GenerateContentConfig(response_mime_type="application/json", response_schema=_LinkPicks, max_output_tokens=4000), timeout=60)
    picks = _LinkPicks.model_validate_json(r.text).picks if r.text else []
    by_id = {s["id"]: s for s in cand}
    with ThreadPoolExecutor(3) as ex:
        pages = list(ex.map(lambda pk: (by_id.get(pk.news_id), wiki.lookup(pk.wiki_query, 3000)), picks[:8]))
    out, seen = [], set()
    for n, pg in pages:
        if n and pg and pg["url"] not in seen:
            seen.add(pg["url"])
            out.append({"date": "", "source": "Wikipedia", "title": pg["title"], "url": pg["url"], "text": pg["text"], "trusted": True, "linked_news": n})
    return out


# ---------------- 2. write questions ----------------
class QDraft(BaseModel):
    type: str = Field(description="mcq | statements | match | true_false")
    question: str = Field(description="The question stem. statements: e.g. 'With reference to X, consider the following statements:'; "
                                      "match: e.g. 'Consider the following pairs:'; true_false: the full statement to judge; mcq: the full question")
    statements: list[str] = Field(description="statements: 2-4 statements; match: 3-4 pairs written 'Item : Match'; true_false: exactly one statement; mcq: empty")
    statement_truth: list[bool] = Field(description="statements/match/true_false: whether each statement or pair is correct, same order; mcq: empty")
    options: list[str] = Field(description="mcq: exactly 4 distinct options; other types: empty")
    answer_index: int = Field(description="mcq: 0-based index of the correct option; other types: 0")
    explanation: str = Field(description="2-3 sentences explaining the answer using the cited sources")
    source_ids: list[int] = Field(description="ids of the sources that contain the facts used")
    topic: str = Field(description="one topic label from the given list")


class QDrafts(BaseModel):
    questions: list[QDraft]


def _src_line(s: dict) -> str:
    head = f"[S{s['id']}] " + (f"{s['date']} · " if s.get("date") else "") + f"{s['source']} — {s['title']}"
    if s.get("linked_news") is not None and "id" in s["linked_news"]:
        head += f" (static concept behind [S{s['linked_news']['id']}])"
    return head + (f" | {s['text']}" if s.get("text") else "")


def _type_counts(n: int, qtypes: list[str]) -> dict[str, int]:
    base, extra = divmod(n, len(qtypes))
    return {t: base + (1 if i < extra else 0) for i, t in enumerate(qtypes)}


def _write_batch(sources: list[dict], count: int, p: dict) -> list[dict]:
    counts = _type_counts(count, p["types"])
    labels = _labels(p)
    mode = p.get("mode", "current")
    has_news = any(s.get("date") for s in sources)
    has_ref = any(s.get("source") == "Wikipedia" for s in sources)
    extra = ""
    if mode == "linked" and has_ref:
        extra += ("- LINKING: at least half of the questions must test the STATIC concept behind a news item, citing BOTH the news "
                  "source and its Wikipedia source (e.g. 'Recently X was in the news. With reference to <concept>, consider the "
                  "following statements: ...').\n")
    if has_ref and not has_news:
        extra += ("- These are STATIC GK questions: test durable syllabus concepts (constitutional provisions, institutions, "
                  "geography, history, economy, environment, science). Do not say 'recently'.\n")
    examples = pyq.examples(3) if p.get("calibrate") else []
    if examples:
        extra += ("- STYLE: match the structure, wording and difficulty of these REAL UPSC Prelims questions, but never reuse "
                  "their facts or topics:\n" + "\n".join(examples) + "\n")
    want = ", ".join(f"{c} × {t}" for t, c in counts.items() if c)
    prompt = (
        "You are a UPSC Civil Services (Prelims) question setter. Write GK questions using ONLY the sources below "
        "(dated news reports and/or Wikipedia reference texts).\n"
        f"Write exactly {count} questions: {want}.\n"
        f"Difficulty: {DIFFICULTY[p['difficulty']]}\n"
        f"Topics to cover (spread across them and across the whole date range): {', '.join(labels)}.\n"
        "Rules:\n"
        "- Every fact needed to answer must be stated in the cited source(s). Never use facts from memory for the correct answer.\n"
        "- Pick NATIONALLY or INTERNATIONALLY significant, exam-worthy facts: central schemes and missions, laws/bills, Supreme Court rulings, "
        "reports and index ranks, international agreements and summits, space/defence milestones, places/species in news, top national "
        "appointments, major awards and championships, key economic data. Prefer official sources (PIB, ministries, DD/AIR) and national papers. "
        "Skip state-level or local administrative news, crime, accidents, gossip, opinions and anything vague.\n"
        "- One fact per question; no two questions about the same event.\n"
        "- Phrase questions as the exam does, without saying 'according to the news'. Do not reveal the answer in the stem.\n"
        "- mcq: 4 plausible options of the same kind (e.g. four countries or four ministries), exactly one correct.\n"
        "- statements: 2-4 statements that are ALL about the SAME subject or event (e.g. one scheme, one report, one mission); never mix "
        "unrelated news in one question. Mark each true or false in statement_truth and mix both. A false statement must change ONE precise "
        "detail that the source states (a number, date, name, place, organisation or ministry) so it is directly contradicted by the source. "
        "Never make a statement false by adding absurd words like 'solely', 'exclusively', 'only' or 'rather than'.\n"
        "- match: 3-4 'Item : Match' pairs of the same kind (e.g. mission : agency, place : event, report : publisher); mark each pair "
        "correctly matched or not, mixing both; a wrong pair swaps in a real item from another pair or source.\n"
        "- true_false: one precise statement; statement_truth has one value; when false, change one precise detail.\n"
        f"- topic: the label that best fits the subject (sports and awards -> 'Awards, Sports & Persons'), one of: {', '.join(labels)}.\n"
        + extra + "\n"
        "SOURCES:\n" + "\n".join(_src_line(s) for s in sources))
    r = news_agent.generate(prompt, types.GenerateContentConfig(response_mime_type="application/json", response_schema=QDrafts,
                                                                 max_output_tokens=32000), timeout=90)
    if not r.text:
        return []
    return [q.model_dump() for q in QDrafts.model_validate_json(r.text).questions]


def _build(q: dict, valid_ids: set[int], labels: list[str]) -> dict | None:
    """Turn a model draft into a final question with a server-computed answer key; None if malformed."""
    t = q.get("type")
    src = [i for i in q.get("source_ids") or [] if i in valid_ids]
    if t not in TYPES or not src or not q.get("question", "").strip():
        return None
    out = {"type": t, "question": q["question"].strip(), "statements": [], "tail": "", "explanation": q.get("explanation", "").strip(),
           "source_ids": src, "topic": q.get("topic") if q.get("topic") in labels else labels[0]}
    st, truth = [s.strip() for s in q.get("statements") or [] if s.strip()], list(q.get("statement_truth") or [])
    if t == "mcq":
        opts = [o.strip() for o in q.get("options") or []]
        a = q.get("answer_index", -1)
        if len(opts) != 4 or len({o.lower() for o in opts}) != 4 or not 0 <= a < 4:
            return None
        correct = opts[a]
        random.shuffle(opts)                       # models tend to put the answer in the same slot
        out.update(options=opts, answer=opts.index(correct))
    elif t == "true_false":
        if len(truth) < 1:
            return None
        if st:
            out["question"] = st[0]
        out.update(options=["True", "False"], answer=0 if truth[0] else 1)
    else:
        if len(st) != len(truth) or not 2 <= len(st) <= 4 or (t == "match" and len(st) < 3):
            return None
        n_true = sum(bool(x) for x in truth)
        out["statements"] = st
        if t == "statements" and len(st) == 2:
            out["tail"] = "Which of the statements given above is/are correct?"
            out["options"] = ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"]
            out["answer"] = {(True, False): 0, (False, True): 1, (True, True): 2, (False, False): 3}[(bool(truth[0]), bool(truth[1]))]
        else:
            out["tail"] = ("How many of the pairs given above are correctly matched?" if t == "match"
                           else "How many of the statements given above are correct?")
            if len(st) == 3:
                out["options"] = ["Only one", "Only two", "All three", "None"]
                out["answer"] = {1: 0, 2: 1, 3: 2, 0: 3}[n_true]
            else:
                if n_true == 0:
                    return None
                out["options"] = ["Only one", "Only two", "Only three", "All four"]
                out["answer"] = n_true - 1
        out["truth"] = [bool(x) for x in truth]
    return out


def _labels(p: dict) -> list[str]:
    return [TOPICS[t][0] for t in p.get("topics", [])] + [SUBJECT_LABELS[x] for x in p.get("subjects", [])] or [TOPICS["polity"][0]]


class _LinkedQ(QDraft):
    pair: int = Field(description="the PAIR number this question is written from")


class _LinkedQs(BaseModel):
    questions: list[_LinkedQ]


def _write_linked(pairs: list[tuple[dict, dict]], k: int, p: dict) -> list[dict]:
    """One question per (news, static concept) pair, each citing BOTH sources: how UPSC links current affairs to the syllabus."""
    pairs = pairs[:k]
    lines = [f"PAIR {i}:\n  NEWS {_src_line(news)}\n  CONCEPT {_src_line(ref)}" for i, (news, ref) in enumerate(pairs, 1)]
    labels = _labels(p)
    prompt = ("You are a UPSC Prelims question setter. For EACH pair write exactly ONE question that starts from the news and tests the "
              "STATIC concept behind it, e.g. 'Recently <event> was in the news. With reference to <concept>, consider the following "
              "statements: ...'. Use only facts stated in the two sources and cite BOTH source ids. Types: statements (2-3 statements "
              "about the concept; a false one changes one precise detail stated in the source) or mcq. "
              f"Difficulty: {DIFFICULTY[p['difficulty']]} topic: one of {', '.join(labels)}.\n\n" + "\n\n".join(lines))
    r = news_agent.generate(prompt, types.GenerateContentConfig(response_mime_type="application/json", response_schema=_LinkedQs,
                                                                 max_output_tokens=20000), timeout=90)
    out = []
    for q in (_LinkedQs.model_validate_json(r.text).questions if r.text else []):
        d = q.model_dump()
        n = d.pop("pair", 0)
        if 1 <= n <= len(pairs):
            news, ref = pairs[n - 1]
            d["source_ids"] = sorted({*d.get("source_ids", []), news["id"], ref["id"]})     # always both
            out.append(d)
    return out


def write(pool: list[dict], p: dict, count: int) -> list[dict]:
    labels = _labels(p)
    valid = {s["id"] for s in pool}
    linked = []
    if p.get("mode") == "linked":
        pairs = [(s["linked_news"], s) for s in pool if s.get("linked_news") is not None and "id" in s["linked_news"]]
        if pairs:
            k = min(len(pairs), max(1, math.ceil(count * 0.6)))
            try:
                linked = [b for b in (_build(q, valid, labels) for q in _write_linked(pairs, k, p)) if b]
            except Exception as e:  # noqa: BLE001
                print(f"[quiz] linked batch failed: {e}")
            count = max(1, count - len(linked))
            pool = [s for s in pool if s.get("linked_news") is None]        # the rest come from the news itself
    batches = max(1, math.ceil(count / 10))
    per = [count // batches + (1 if i < count % batches else 0) for i in range(batches)]
    shards = [pool[i::batches] for i in range(batches)]           # each batch spans the whole period

    def run(i):
        try:
            return _write_batch(shards[i], per[i], p)
        except Exception as e:  # noqa: BLE001
            print(f"[quiz] write batch failed: {e}")
            return []

    with ThreadPoolExecutor(3) as ex:
        drafts = [q for part in ex.map(run, range(batches)) for q in part]
    return linked + [b for b in (_build(q, valid, labels) for q in drafts) if b]


# ---------------- 3. fact-check ----------------
class Check(BaseModel):
    index: int
    supported: bool = Field(description="the marked correct answer is fully supported by the cited sources")
    single_correct: bool = Field(description="exactly one option is correct and the question is unambiguous")
    duplicate_of: int = Field(description="index of an earlier question that tests the same fact, or -1")
    exam_worthy: bool = Field(description="true only if the question is about a nationally or internationally significant matter "
                                          "a UPSC aspirant should know (not a state-level/local administrative item or trivia), and, "
                                          "for match questions, all pairs are of the same kind")
    issue: str = Field(description="short reason if not supported/ambiguous, else empty")


class Checks(BaseModel):
    checks: list[Check]


def _render(i: int, q: dict) -> str:
    lines = [f"Q{i} [{q['type']}] {q['question']}"]
    lines += [f"  {k + 1}. {s}  (marked {'TRUE' if q['truth'][k] else 'FALSE'})" for k, s in enumerate(q.get("statements", []))]
    if q.get("tail"):
        lines.append("  " + q["tail"])
    lines += [f"  ({'abcd'[k]}) {o}" for k, o in enumerate(q["options"])]
    lines.append(f"  MARKED ANSWER: ({'abcd'[q['answer']]}) {q['options'][q['answer']]} · cites: {', '.join('S%d' % s for s in q['source_ids'])}")
    return "\n".join(lines)


def _check_batch(qs: list[dict], pool_by_id: dict) -> dict[int, Check] | None:
    ids = sorted({s for q in qs for s in q["source_ids"]})
    prompt = ("Fact-check these quiz questions strictly against the cited sources. For each question decide: is the marked answer "
              "(and every TRUE/FALSE marking) fully supported by the cited source text? Is exactly one option correct, with no ambiguity? "
              "Is it a duplicate of an earlier question in this list (same fact)? Be strict: if the source does not clearly state it, "
              "supported=false. Also mark single_correct=false when a statement-type question mixes unrelated subjects or when a false "
              "statement is only false because of an exaggerating word such as 'solely' or 'exclusively'.\n\nQUESTIONS:\n" + "\n\n".join(_render(i, q) for i, q in enumerate(qs)) +
              "\n\nSOURCES:\n" + "\n".join(_src_line(pool_by_id[s]) for s in ids if s in pool_by_id))
    try:
        r = news_agent.generate(prompt, types.GenerateContentConfig(response_mime_type="application/json", response_schema=Checks,
                                                                     max_output_tokens=16000), timeout=90)
        return {c.index: c for c in Checks.model_validate_json(r.text).checks} if r.text else None
    except Exception as e:  # noqa: BLE001
        print(f"[quiz] check batch failed: {e}")
        return None


def _similar(a: str, b: str, threshold: float = 0.6) -> bool:
    wa, wb = set(re.findall(r"\w{4,}", a.lower())), set(re.findall(r"\w{4,}", b.lower()))
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) > threshold


def _same_event(a: dict, b: dict, by_id: dict) -> bool:
    """Two questions are about the same news event if they cite the same report or near-identical headlines."""
    if set(a["source_ids"]) & set(b["source_ids"]):
        return True
    ta = [by_id[i]["title"] for i in a["source_ids"] if i in by_id]
    tb = [by_id[i]["title"] for i in b["source_ids"] if i in by_id]
    return any(_similar(x, y, 0.45) for x in ta for y in tb)


def one_per_event(qs: list[dict], pool: list[dict]) -> list[dict]:
    by_id = {s["id"]: s for s in pool}
    kept = []
    for q in qs:
        if not any(_same_event(q, k, by_id) for k in kept):
            kept.append(q)
    return kept


def check(qs: list[dict], pool: list[dict]) -> tuple[list[dict], bool]:
    """Returns (kept questions, fully_checked). Unverifiable batches are dropped rather than trusted."""
    by_id = {s["id"]: s for s in pool}
    batches = [qs[i:i + 12] for i in range(0, len(qs), 12)]
    with ThreadPoolExecutor(3) as ex:
        results = list(ex.map(lambda b: _check_batch(b, by_id), batches))
    kept, all_ok = [], True
    for b, res in zip(batches, results):
        if res is None:
            all_ok = False
            continue
        for i, q in enumerate(b):
            c = res.get(i)
            if c and c.supported and c.single_correct and c.exam_worthy and c.duplicate_of < 0:
                if not any(_similar(q["question"] + " ".join(q["statements"]), k["question"] + " ".join(k["statements"])) for k in kept):
                    kept.append(q)
    return kept, all_ok


# ---------------- generation job ----------------
def _set(qid, **fields):
    _col("quizzes").update_one({"_id": qid}, {"$set": fields})


def _friendly(e: Exception) -> str:
    if isinstance(e, genai_errors.APIError):
        code = getattr(e, "code", None)
        if code == 429:
            return "The Gemini free-tier limit was reached. Try again in a few minutes."
        if code in (500, 503, 504):
            return "Google's Gemini servers are overloaded right now. Try again in a minute."
        return f"Gemini error ({code})."
    if news_agent.is_timeout(e):
        return "Gemini took too long to respond. Try again in a minute."
    return str(e) or type(e).__name__


def _generate(qid: ObjectId):
    doc = _col("quizzes").find_one({"_id": qid})
    p = doc["params"]
    t0 = time.time()
    try:
        _set(qid, stage="gathering", stage_note="Collecting sources…")
        say = lambda m: _set(qid, stage_note=m)  # noqa: E731
        pool = gather(p, progress=say) if p.get("topics") else []
        if p.get("mode") == "linked" and pool:
            pool += gather_linked(pool, progress=say)
        if p.get("subjects"):
            pool += gather_static(p, progress=say)
        for i, it in enumerate(pool):
            it["id"] = i
        need = 4 if not p.get("topics") else max(8, p["questions"] // 2)
        if len(pool) < need:
            raise RuntimeError(f"Only {len(pool)} sources were found for these settings — too few for a fair quiz. "
                               "Try a longer timeline or more topics/subjects.")
        n_news = sum(1 for s in pool if s.get("date"))
        _set(qid, stage="writing", stage_note=f"Found {n_news} news reports and {len(pool) - n_news} reference articles. Writing questions…",
             source_count=len(pool))
        target = p["questions"]
        drafts = write(pool, p, math.ceil(target * 1.35))
        _set(qid, stage="checking", stage_note=f"Fact-checking {len(drafts)} questions against their sources…")
        kept, verified = check(drafts, pool)
        kept = one_per_event(kept, pool)                            # at most one question per news event
        if len(kept) < target and time.time() - t0 < 240:          # top up from news not used yet
            used = {s for q in kept for s in q["source_ids"]}
            rest = [s for s in pool if s["id"] not in used] or pool
            more = write(rest, p, math.ceil((target - len(kept)) * 1.6))
            extra, ok2 = check(more, pool)
            verified = verified and ok2
            kept = one_per_event(kept + extra, pool)
        if not kept:
            raise RuntimeError("No question passed the fact-check. Please try again.")
        kept = kept[:target]
        by_id = {s["id"]: s for s in pool}
        random.shuffle(kept)
        for q in kept:
            q["sources"] = [{k: by_id[s][k] for k in ("title", "source", "url", "date")} for s in q.pop("source_ids") if s in by_id]
            q.pop("truth", None)
        for s in pool:
            s.pop("linked_news", None)
        note = "" if len(kept) == target else f"Only {len(kept)} of {target} questions passed the fact-check."
        _set(qid, status="ready", stage="ready", stage_note=note, questions=kept, verified=verified, ready_at=db.now(),
             seconds=round(time.time() - t0))
        print(f"[quiz] {qid} ready: {len(kept)}/{target} questions from {len(pool)} sources in {time.time() - t0:.0f}s")
    except Exception as e:  # noqa: BLE001
        print(f"[quiz] {qid} failed: {e}")
        _set(qid, status="failed", stage="failed", error=_friendly(e))


def create(user_id, params: dict, kind: str = "manual") -> ObjectId:
    if params.get("mode") == "weak":
        params = weak_params(user_id, params)
    p = validate(params)
    col = _col("quizzes")
    if p["mode"] == "pyq":                            # real past questions: no generation needed
        rows = pyq.sample(p["questions"], p["years"], p["subjects"])
        if not rows:
            raise ValueError("The PYQ bank is empty for these years/subjects. Build it from the PYQ tab first.")
        qs = pyq.as_quiz_questions(rows)
        return col.insert_one({"user_id": user_id, "title": title_for(p), "kind": kind, "params": {**p, "questions": len(qs)},
                               "status": "ready", "stage": "ready", "stage_note": "", "created_at": db.now(), "ready_at": db.now(),
                               "questions": qs, "verified": True, "source_count": len({r["year"] for r in rows})}).inserted_id
    if col.count_documents({"user_id": user_id, "status": "generating"}) >= 2:
        raise ValueError("You already have 2 quizzes being prepared. Please wait for them to finish.")
    if col.count_documents({"user_id": user_id, "created_at": {"$gte": db.now() - timedelta(days=1)}}) >= 25:
        raise ValueError("Daily limit reached (25 quizzes a day).")
    qid = col.insert_one({"user_id": user_id, "title": title_for(p), "kind": kind, "params": p, "status": "generating",
                          "stage": "queued", "stage_note": "Waiting to start…", "created_at": db.now(), "questions": []}).inserted_id
    _worker.submit(_generate, qid)
    return qid


def resume_unfinished():
    """After a server restart, re-queue quizzes that were mid-generation."""
    try:
        for d in _col("quizzes").find({"status": "generating"}, {"_id": 1}):
            _worker.submit(_generate, d["_id"])
    except Exception:  # noqa: BLE001
        pass


# ---------------- reading, attempts and grading ----------------
def _oid(x):
    return db.oid(x)


def get(user_id, quiz_id) -> dict | None:
    qid = _oid(quiz_id)
    return _col("quizzes").find_one({"_id": qid, "user_id": user_id}) if qid else None


def public(doc: dict, with_answers: bool = False) -> dict:
    qs = []
    for q in doc.get("questions", []):
        item = {k: q[k] for k in ("type", "question", "statements", "tail", "options", "topic")}
        if with_answers:
            item.update(answer=q["answer"], explanation=q["explanation"], sources=q["sources"], answer_note=q.get("answer_note", ""))
        qs.append(item)
    p = doc["params"]
    return {"id": str(doc["_id"]), "title": doc["title"], "kind": doc.get("kind", "manual"), "status": doc["status"],
            "stage": doc.get("stage"), "stage_note": doc.get("stage_note", ""), "error": doc.get("error"),
            "params": p, "mode_label": MODES.get(p.get("mode", "current"), ""),
            "type_labels": ["Previous-year UPSC questions"] if p.get("mode") == "pyq" else [TYPES[t] for t in p["types"]],
            "topic_labels": _labels(p),
            "verified": doc.get("verified", True), "source_count": doc.get("source_count"), "questions": qs,
            "count": len(doc.get("questions", [])), "created_at": doc["created_at"].isoformat()}


def list_for(user_id) -> list[dict]:
    quizzes = list(_col("quizzes").find({"user_id": user_id}, {"questions.explanation": 0, "questions.sources": 0})
                   .sort("created_at", -1).limit(60))
    stats = {}
    for a in _col("quiz_attempts").find({"user_id": user_id, "submitted_at": {"$ne": None}}, {"quiz_id": 1, "score": 1}):
        s = stats.setdefault(a["quiz_id"], {"attempts": 0, "best": None})
        s["attempts"] += 1
        s["best"] = a["score"]["percent"] if s["best"] is None else max(s["best"], a["score"]["percent"])
    out = []
    for d in quizzes:
        s = stats.get(d["_id"], {"attempts": 0, "best": None})
        out.append({"id": str(d["_id"]), "title": d["title"], "kind": d.get("kind", "manual"), "status": d["status"],
                    "stage_note": d.get("stage_note", ""), "error": d.get("error"), "count": len(d.get("questions", [])),
                    "duration": d["params"]["duration"], "created_at": d["created_at"].isoformat(), **s})
    return out


def start_attempt(user_id, doc: dict) -> dict:
    col = _col("quiz_attempts")
    now = db.now()
    open_a = col.find_one({"quiz_id": doc["_id"], "user_id": user_id, "submitted_at": None}, sort=[("started_at", -1)])
    if open_a and (open_a.get("deadline") is None or open_a["deadline"] > now):
        a = open_a                                     # resume an attempt that is still running
    else:
        dur = doc["params"]["duration"]
        a = {"quiz_id": doc["_id"], "user_id": user_id, "started_at": now, "submitted_at": None,
             "deadline": now + timedelta(minutes=dur) if dur else None, "answers": []}
        a["_id"] = col.insert_one(a).inserted_id
    return {"attempt_id": str(a["_id"]), "started_at": a["started_at"].isoformat(),
            "deadline": a["deadline"].isoformat() if a.get("deadline") else None, "server_now": now.isoformat()}


def _score(doc: dict, answers: list) -> dict:
    qs = doc["questions"]
    correct = wrong = 0
    per_topic: dict[str, list[int]] = {}
    for i, q in enumerate(qs):
        a = answers[i] if i < len(answers) else None
        t = per_topic.setdefault(q["topic"], [0, 0])
        t[1] += 1
        if a is None:
            continue
        if a == q["answer"]:
            correct += 1
            t[0] += 1
        else:
            wrong += 1
    n = len(qs)
    return {"correct": correct, "wrong": wrong, "unanswered": n - correct - wrong, "total": n,
            "percent": round(100 * correct / n) if n else 0,
            "upsc_marks": round(2 * correct - 0.66 * wrong, 2), "upsc_max": 2 * n,     # +2 per right answer, -1/3 of that per wrong one
            "by_topic": {k: {"correct": v[0], "total": v[1]} for k, v in per_topic.items()}}


def submit(user_id, doc: dict, attempt_id: str, answers: list) -> dict:
    col = _col("quiz_attempts")
    aid = _oid(attempt_id)
    a = col.find_one({"_id": aid, "user_id": user_id, "quiz_id": doc["_id"]}) if aid else None
    if not a:
        raise ValueError("That attempt was not found.")
    if a.get("submitted_at"):
        return review(doc, a)
    n = len(doc["questions"])
    clean = []
    for i in range(n):
        v = answers[i] if i < len(answers) else None
        clean.append(v if isinstance(v, int) and 0 <= v < len(doc["questions"][i]["options"]) else None)
    now = db.now()
    late = bool(a.get("deadline") and now > a["deadline"] + timedelta(seconds=45))
    score = _score(doc, clean)
    col.update_one({"_id": aid}, {"$set": {"answers": clean, "submitted_at": now, "late": late, "score": score,
                                           "seconds": round((now - a["started_at"]).total_seconds())}})
    return review(doc, col.find_one({"_id": aid}))


def review(doc: dict, a: dict) -> dict:
    return {"quiz": public(doc, with_answers=True), "attempt_id": str(a["_id"]), "answers": a["answers"], "score": a["score"],
            "late": a.get("late", False), "seconds": a.get("seconds"), "submitted_at": a["submitted_at"].isoformat()}


def last_review(user_id, doc: dict) -> dict | None:
    a = _col("quiz_attempts").find_one({"quiz_id": doc["_id"], "user_id": user_id, "submitted_at": {"$ne": None}}, sort=[("submitted_at", -1)])
    return review(doc, a) if a else None


def delete(user_id, doc: dict):
    _col("quiz_attempts").delete_many({"quiz_id": doc["_id"], "user_id": user_id})
    _col("quizzes").delete_one({"_id": doc["_id"], "user_id": user_id})


# ---------------- schedules ----------------
DEFAULT_SCHEDULE = {c: {"enabled": False, "questions": q, "duration": d} for c, q, d in
                    [("week", 10, 12), ("month", 25, 30), ("2m", 30, 36), ("3m", 40, 48), ("6m", 50, 60), ("1y", 50, 60)]}


def get_schedule(user_id) -> dict:
    s = _col("quiz_schedules").find_one({"user_id": user_id}) or {}
    cad = {c: {**DEFAULT_SCHEDULE[c], **(s.get("cadences", {}).get(c) or {})} for c in CADENCES}
    nxt = {c: v.isoformat() for c, v in (s.get("next_due") or {}).items() if cad.get(c, {}).get("enabled")}
    return {"cadences": cad, "types": s.get("types", ["mcq", "statements"]), "difficulty": s.get("difficulty", "upsc"),
            "topics": s.get("topics", list(TOPICS)), "next_due": nxt}


def save_schedule(user_id, data: dict) -> dict:
    cur = _col("quiz_schedules").find_one({"user_id": user_id}) or {}
    next_due = cur.get("next_due", {})
    cad = {}
    for c in CADENCES:
        row = (data.get("cadences") or {}).get(c) or {}
        enabled = bool(row.get("enabled"))
        v = validate({"period": c, "questions": row.get("questions", DEFAULT_SCHEDULE[c]["questions"]),
                      "duration": row.get("duration", DEFAULT_SCHEDULE[c]["duration"]),
                      "types": data.get("types"), "topics": data.get("topics"), "difficulty": data.get("difficulty")})
        cad[c] = {"enabled": enabled, "questions": v["questions"], "duration": v["duration"]}
        if enabled and c not in next_due:
            next_due[c] = db.now()                     # first quiz is prepared right away
        if not enabled:
            next_due.pop(c, None)
    v = validate({"period": "week", "types": data.get("types"), "topics": data.get("topics"), "difficulty": data.get("difficulty")})
    _col("quiz_schedules").update_one({"user_id": user_id}, {"$set": {
        "cadences": cad, "types": v["types"], "topics": v["topics"], "difficulty": v["difficulty"], "next_due": next_due,
        "updated_at": db.now()}}, upsert=True)
    return get_schedule(user_id)


def run_due_schedules():
    """Called by the app's scheduler: prepare every scheduled quiz that is due."""
    now = db.now()
    for s in _col("quiz_schedules").find({}):
        for c, due in (s.get("next_due") or {}).items():
            row = (s.get("cadences") or {}).get(c) or {}
            if not row.get("enabled") or due > now:
                continue
            _col("quiz_schedules").update_one({"_id": s["_id"]}, {"$set": {f"next_due.{c}": now + timedelta(days=PERIODS[c][0])}})
            try:
                create(s["user_id"], {"period": c, "questions": row["questions"], "duration": row["duration"],
                                      "types": s.get("types"), "topics": s.get("topics"), "difficulty": s.get("difficulty")},
                       kind="scheduled")
            except ValueError as e:
                print(f"[quiz] scheduled {c} quiz skipped: {e}")



# ---------------- progress: accuracy by topic, trend, weak areas ----------------
LABEL_TO_TOPIC = {v[0]: k for k, v in TOPICS.items()}
LABEL_TO_SUBJECT = {v: k for k, v in SUBJECT_LABELS.items()}


def progress(user_id) -> dict:
    atts = list(_col("quiz_attempts").find({"user_id": user_id, "submitted_at": {"$ne": None}}).sort("submitted_at", 1))
    quizzes = {q["_id"]: q for q in _col("quizzes").find({"_id": {"$in": list({a["quiz_id"] for a in atts})}},
                                                         {"questions.topic": 1, "questions.answer": 1, "questions.type": 1, "title": 1, "params.mode": 1})}
    topics: dict[str, dict] = {}
    qtypes: dict[str, dict] = {}
    history = []
    for a in atts:
        q = quizzes.get(a["quiz_id"])
        if not q:
            continue
        for i, qq in enumerate(q.get("questions", [])):
            ans = a["answers"][i] if i < len(a.get("answers", [])) else None
            res = "skipped" if ans is None else ("correct" if ans == qq["answer"] else "wrong")
            for bucket, key in ((topics, qq.get("topic", "Other")), (qtypes, qq.get("type", "mcq"))):
                b = bucket.setdefault(key, {"correct": 0, "wrong": 0, "skipped": 0, "recent": []})
                b[res] += 1
                b["recent"].append(1 if res == "correct" else 0)
        sc = a.get("score", {})
        history.append({"date": a["submitted_at"].isoformat(), "title": q["title"], "percent": sc.get("percent", 0),
                        "marks": sc.get("upsc_marks"), "max": sc.get("upsc_max"), "mode": (q.get("params") or {}).get("mode", "current")})

    def summarise(name, b):
        seen = b["correct"] + b["wrong"] + b["skipped"]
        recent = b["recent"][-10:]
        return {"name": name, "seen": seen, "correct": b["correct"], "wrong": b["wrong"], "skipped": b["skipped"],
                "accuracy": round(100 * b["correct"] / seen) if seen else 0,
                "recent_accuracy": round(100 * sum(recent) / len(recent)) if recent else 0}

    tops = sorted((summarise(k, v) for k, v in topics.items()), key=lambda x: x["accuracy"])
    weak = [t for t in tops if t["seen"] >= 3 and t["accuracy"] < 70][:3]
    seen = sum(t["seen"] for t in tops)
    return {"topics": tops, "types": [summarise(TYPES.get(k, "Previous-year question" if k == "pyq" else k), v) for k, v in qtypes.items()],
            "history": history[-30:], "weak": weak, "attempts": len(history), "questions_seen": seen,
            "accuracy": round(100 * sum(t["correct"] for t in tops) / seen) if seen else 0,
            "pyq_weightage": {pyq.SUBJECTS[k]: v for k, v in pyq.weightage().items()}}


def weak_params(user_id, params: dict) -> dict:
    weak = progress(user_id)["weak"]
    if not weak:
        raise ValueError("No weak areas yet — take a few quizzes first (a topic needs at least 3 answered questions).")
    topics = [LABEL_TO_TOPIC[w["name"]] for w in weak if w["name"] in LABEL_TO_TOPIC]
    subjects = [LABEL_TO_SUBJECT[w["name"]] for w in weak if w["name"] in LABEL_TO_SUBJECT
                and (LABEL_TO_SUBJECT[w["name"]] in STATIC_TOPICS or LABEL_TO_SUBJECT[w["name"]] == "budget")]
    if LABEL_TO_SUBJECT.get(next((w["name"] for w in weak if w["name"] in LABEL_TO_SUBJECT), ""), "") == "current" and not topics:
        topics = ["ir", "schemes"]
    return {**params, "mode": "weak", "topics": topics, "subjects": subjects, "period": params.get("period") or "3m"}
