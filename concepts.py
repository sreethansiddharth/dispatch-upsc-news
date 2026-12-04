"""Static concepts behind a news story ("static + current linking").

UPSC rarely asks *what happened*; it asks about the concept behind it (news: "new Ramsar site" -> exam: the Ramsar
Convention, Montreux Record...). For one article this module:
  1. asks Gemini which 2-3 static syllabus concepts an exam question on this news would test,
  2. fetches each concept's Wikipedia article (wiki.py) as the reference text,
  3. writes short notes ONLY from that text, how the news links to it, and practice questions that cite the news
     report and/or the Wikipedia page,
  4. fact-checks the questions with the quiz agent's checker and keeps only supported ones.
Results are cached per article in MongoDB (collection concepts) and shared by all users.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from google.genai import types
from pydantic import BaseModel, Field

import db
import news_agent
import quiz
import wiki

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


class Pick(BaseModel):
    name: str = Field(description="the static concept, e.g. 'Ramsar Convention'")
    wiki_query: str = Field(description="the best English Wikipedia article title or search phrase for it")
    why: str = Field(description="one sentence: why this concept is what an exam question on the news would test")


class Picks(BaseModel):
    concepts: list[Pick]


class Note(BaseModel):
    source_id: int = Field(description="the [S#] id of the Wikipedia source this concept comes from")
    name: str
    notes: list[str] = Field(description="4-6 crisp exam-relevant facts taken ONLY from that Wikipedia text")
    link: str = Field(description="1-2 sentences linking the news story to this concept, using only the two texts")


class LinkedDraft(quiz.QDraft):
    links_news: bool = Field(description="true if the question starts from the news story (it then must cite S0 too)")


class Written(BaseModel):
    concepts: list[Note]
    questions: list[LinkedDraft]


def _article(aid: str) -> dict | None:
    a = db.database().articles.find_one({"_id": aid})
    if not a:
        return None
    ai = a.get("ai") or {}
    facts = (ai.get("upsc") or {}).get("prelims_facts") or []
    text = " ".join(filter(None, [ai.get("summary", ""), " ".join(ai.get("key_points") or []), ("Facts: " + "; ".join(facts)) if facts else ""]))
    d = news_agent.local_date(a.get("published"))
    return {"id": 0, "date": d.isoformat() if d else "", "source": a.get("source", ""), "title": a.get("title", ""),
            "url": a.get("url", ""), "text": text[:1500]}


def get(aid: str) -> dict | None:
    return db.database().concepts.find_one({"_id": aid}, {"_id": 0})


def build(aid: str) -> dict:
    """Return the cached concepts for an article, building them first if needed (takes ~20-40 s)."""
    with _guard:
        lock = _locks.setdefault(aid, threading.Lock())
    with lock:
        hit = get(aid)
        if hit:
            return hit
        news = _article(aid)
        if not news:
            raise ValueError("This story isn't in the database yet — open the page it's on first.")
        picks = news_agent.generate(
            "A UPSC Civil Services aspirant is reading this news. Which 2-3 STATIC syllabus concepts (institutions, laws, "
            "constitutional provisions, conventions/treaties, organisations, geographical features, species/ecosystems, scientific "
            "ideas, schemes' parent frameworks, historical background) would a UPSC question on it actually test? Prefer concepts that "
            "have their own Wikipedia article.\n\n" + quiz._src_line(news),
            types.GenerateContentConfig(response_mime_type="application/json", response_schema=Picks, max_output_tokens=4000), timeout=60)
        chosen = Picks.model_validate_json(picks.text).concepts[:3] if picks.text else []
        with ThreadPoolExecutor(3) as ex:
            pages = list(ex.map(lambda c: wiki.lookup(c.wiki_query, 4500), chosen))
        pool, whys = [news], {}
        for c, p in zip(chosen, pages):
            if p and not any(x.get("url") == p["url"] for x in pool):
                pool.append({"id": len(pool), "date": "", "source": "Wikipedia", "title": p["title"], "url": p["url"], "text": p["text"]})
                whys[len(pool) - 1] = c.why
        if len(pool) == 1:
            raise RuntimeError("Couldn't find reference articles for the concepts behind this story.")
        w = news_agent.generate(
            "Teach the static concepts behind this news to a UPSC aspirant, using ONLY the sources below ([S0] is the news report, the "
            "rest are Wikipedia articles).\nFor each Wikipedia source write: 4-6 crisp, exam-relevant facts taken only from it (dates, "
            "articles, bodies, features, numbers that the text states), and 1-2 sentences linking the news to the concept.\n"
            "Then, for EACH Wikipedia source, write TWO UPSC-style practice questions:\n"
            "  (1) a LINKING question that starts from the news (e.g. 'Recently <event> was in the news. With reference to <concept>, "
            "consider the following statements...'); set links_news=true and cite S0 AND that Wikipedia source;\n"
            "  (2) a question on the concept itself; links_news=false, cite that Wikipedia source.\n"
            "Types allowed: mcq or statements (2-3 statements about ONE subject; a false statement changes one precise detail stated in "
            "the source). Every fact used must be stated in the cited source(s). Never make a statement false with words like 'solely'.\n\nSOURCES:\n"
            + "\n".join(quiz._src_line(s) for s in pool),
            types.GenerateContentConfig(response_mime_type="application/json", response_schema=Written, max_output_tokens=20000), timeout=90)
        out = Written.model_validate_json(w.text) if w.text else Written(concepts=[], questions=[])
        labels = [quiz.TOPICS[t][0] for t in quiz.TOPICS]
        drafts = []
        for q in out.questions:
            d = q.model_dump()
            if d.pop("links_news", False) and 0 not in d["source_ids"]:
                d["source_ids"] = [0] + d["source_ids"]          # a linking question is checked against the news report too
            drafts.append(d)
        built = [b for b in (quiz._build(d, {s["id"] for s in pool}, labels) for d in drafts) if b]
        kept, _ = quiz.check(built, pool) if built else ([], True)
        by_id = {s["id"]: s for s in pool}
        for q in kept:
            q["sources"] = [{k: by_id[s][k] for k in ("title", "source", "url", "date")} for s in q.pop("source_ids") if s in by_id]
            q.pop("truth", None)
        concepts = []
        for n in out.concepts:
            s = by_id.get(n.source_id)
            if s and s["source"] == "Wikipedia":
                concepts.append({"name": n.name, "title": s["title"], "url": s["url"], "why": whys.get(n.source_id, ""),
                                 "notes": n.notes[:6], "link": n.link})
        doc = {"_id": aid, "news": {k: news[k] for k in ("title", "source", "url", "date")}, "concepts": concepts,
               "questions": kept, "created": db.now()}
        if concepts:
            db.database().concepts.replace_one({"_id": aid}, doc, upsert=True)
        doc.pop("_id")
        return doc
