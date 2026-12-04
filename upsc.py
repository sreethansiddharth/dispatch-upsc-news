"""UPSC Desk: India-focused stories from UPSC-standard sources with DIRECT publisher links.

  collect()  - headlines from The Hindu, The Indian Express and PIB RSS feeds, grouped into "desks"
               (editorials, explained, national, international, economy, science & environment, PIB). Instant.
  enrich()   - downloads each article's full text, then Gemini writes a summary FROM THAT TEXT plus syllabus tags,
               Prelims facts, a Mains angle and vocabulary.

Because these links are direct (not Google News redirects), the whole article can be read.
"""
import html
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlparse

from google.genai import types
from pydantic import BaseModel, Field

import news_agent

LIMIT = int(os.getenv("UPSC_ARTICLES", "12"))
TEXT_CHARS = 5500          # how much of each article is given to the model
CHUNK = 4                  # stories per Gemini call (several calls run in parallel)

DESKS = [("all", "All desks"), ("editorials", "Editorials"), ("explained", "Explained"), ("national", "National & Polity"),
         ("international", "International"), ("economy", "Economy"), ("sci_env", "Science & Environment"), ("pib", "PIB Releases"),
         ("docs", "Budget & Survey")]
# (desk, publisher, section label shown on the card, feed URL)
FEEDS = [
    ("editorials", "The Hindu", "Editorial", "https://www.thehindu.com/opinion/editorial/feeder/default.rss"),
    ("editorials", "The Indian Express", "Editorial", "https://indianexpress.com/section/opinion/editorials/feed/"),
    ("explained", "The Indian Express", "Explained", "https://indianexpress.com/section/explained/feed/"),
    ("national", "The Hindu", "National", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("national", "The Indian Express", "India", "https://indianexpress.com/section/india/feed/"),
    ("international", "The Hindu", "International", "https://www.thehindu.com/news/international/feeder/default.rss"),
    ("international", "The Indian Express", "World", "https://indianexpress.com/section/world/feed/"),
    ("economy", "The Hindu", "Economy", "https://www.thehindu.com/business/Economy/feeder/default.rss"),
    ("economy", "The Indian Express", "Economy", "https://indianexpress.com/section/business/economy/feed/"),
    ("sci_env", "The Hindu", "Science", "https://www.thehindu.com/sci-tech/science/feeder/default.rss"),
    ("sci_env", "The Hindu", "Environment", "https://www.thehindu.com/sci-tech/energy-and-environment/feeder/default.rss"),
    ("pib", "PIB", "Press release", "https://pib.gov.in/allRel.aspx?reg=3&lang=1"),     # English releases (the RSS feed is Hindi-only)
]
DESK_IDS = {d[0] for d in DESKS}
# keyword fallback for relevant stories the model left untagged (first match wins)
KEYWORD_TAGS = [
    (r"\b(gdp|inflation|rbi|repo rate|budget|fiscal|tariff|trade|gst|rupee|bank|economy|economic|growth|export|import)\b", "GS3 · Economy"),
    (r"\b(constitution|parliament|lok sabha|rajya sabha|supreme court|high court|bill|amendment|election|delimitation)\b", "GS2 · Polity & Constitution"),
    (r"\b(treaty|diplomat\w*|foreign|bilateral|summit|nato|china|pakistan|ukraine|gaza|united nations)\b", "GS2 · International Relations"),
    (r"\b(climate|biodiversity|wildlife|pollution|forest|emissions?|environment)\b", "GS3 · Environment & Ecology"),
    (r"\b(isro|satellite|quantum|vaccine|space|semiconductor)\b", "GS3 · Science & Tech"),
    (r"\b(farm\w*|crop|msp|agricultur\w*|fertili[sz]er)\b", "GS3 · Agriculture"),
    (r"\b(ethics|integrity|corruption|probity)\b", "GS4 · Ethics & Integrity"),
]


def _guess_tag(text: str) -> str | None:
    for pattern, tag in KEYWORD_TAGS:
        if re.search(pattern, text.lower()):
            return tag
    return None


# default syllabus tag by section, used only when a story is relevant but the model returned no tag
SECTION_DEFAULT = {"Economy": "GS3 · Economy", "International": "GS2 · International Relations", "World": "GS2 · International Relations",
                   "Science": "GS3 · Science & Tech", "Environment": "GS3 · Environment & Ecology", "National": "GS2 · Governance",
                   "India": "GS2 · Governance", "Press release": "GS2 · Governance"}
ALL_ORDER = ["editorials", "explained", "national", "international", "economy", "sci_env", "pib"]   # round-robin order for "All desks"


# ---------------- headlines ----------------
def _get(url: str, limit: int = 3_000_000) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=news_agent.UA), timeout=20) as r:
        return r.read(limit)


def _read_pib_english(feed: tuple) -> list[dict]:
    """PIB's English 'all releases' page, grouped by ministry (its RSS feed only serves Hindi)."""
    desk, publisher, label, url = feed
    try:
        h = _get(url).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return []
    out, now = [], datetime.now(timezone.utc).isoformat()
    for block in re.finditer(r"<h3 class='font104'>(.*?)</h3>(.*?)</ul>", h, re.S):
        ministry = html.unescape(re.sub(r"<[^>]+>", "", block.group(1))).strip()
        for title, prid in re.findall(r"<a title='([^']*)' href='/PressReleaseDetail\.aspx\?PRID=(\d+)'", block.group(2)):
            t = html.unescape(title).strip()
            if t.isupper():                    # some releases are ALL CAPS: use title case, small words lower
                small = {"of", "to", "on", "in", "the", "and", "for", "at", "by", "a", "an", "with", "from", "as"}
                t = " ".join(w if i and w.lower() in small else w.capitalize() for i, w in enumerate(t.lower().split()))
            out.append({"desk": desk, "title": t, "source": "PIB", "section": ministry[:48] or label,
                        "url": f"https://pib.gov.in/PressReleasePage.aspx?PRID={prid}", "published": now,
                        "blurb": f"Press release · {ministry}", "related": [], "level": "upsc"})
    return out


def _read_feed(feed: tuple) -> list[dict]:
    desk, publisher, label, url = feed
    if "allRel.aspx" in url:
        return _read_pib_english(feed)
    try:
        root = ET.fromstring(_get(url))
    except Exception:  # noqa: BLE001 - one broken feed must not break the desk
        return []
    out = []
    for it in root.iter("item"):
        title = news_agent._text(it.findtext("title"))
        link = (it.findtext("link") or "").strip()
        if not title or not link.startswith("http"):
            continue
        if publisher == "The Hindu" and label == "National" and len(urlparse(link).path.strip("/").split("/")) > 3:
            continue           # /news/national/<state>/... are state-level stories; keep true national ones
        try:
            published = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc).isoformat()
        except Exception:  # noqa: BLE001
            published = None
        out.append({"desk": desk, "title": title, "source": publisher, "section": label, "url": link, "published": published,
                    "blurb": news_agent._text(it.findtext("description"))[:600], "related": [], "level": "upsc"})
    return out


def collect(desk: str = "all", limit: int | None = None) -> dict:
    limit = limit or LIMIT
    desk = desk if desk in DESK_IDS else "all"
    if desk == "docs":                                   # official Budget + Economic Survey notes (docs.py)
        import docs
        rows = docs.items()
        return {"items": rows, "counts": {"upsc": len(rows)}, "requested_level": "upsc"}
    feeds = [f for f in FEEDS if desk == "all" or f[0] == desk]
    with ThreadPoolExecutor(len(feeds)) as ex:
        results = list(ex.map(_read_feed, feeds))
    by_desk: dict[str, list[dict]] = {}
    for items in results:
        for it in items:
            by_desk.setdefault(it["desk"], []).append(it)
    for lst in by_desk.values():
        lst.sort(key=lambda x: x["published"] or "", reverse=True)
    picked, seen = [], set()
    if desk == "all":                       # a few from every desk so one section can't crowd out the rest
        queues = [by_desk.get(d, []) for d in ALL_ORDER]
        i = 0
        while len(picked) < limit and any(i < len(q) for q in queues):
            for q in queues:
                if i < len(q) and len(picked) < limit:
                    key = re.sub(r"\W+", "", q[i]["title"].lower())[:80]
                    if key not in seen:
                        seen.add(key)
                        picked.append(q[i])
            i += 1
    else:
        for it in by_desk.get(desk, []):
            key = re.sub(r"\W+", "", it["title"].lower())[:80]
            if key not in seen and len(picked) < limit:
                seen.add(key)
                picked.append(it)
    for i, it in enumerate(picked):
        it["id"] = i
    return {"items": picked, "counts": {"upsc": len(picked)}, "requested_level": "upsc"}


# ---------------- full article text ----------------
class _Page(HTMLParser):
    SKIP = ("script", "style", "nav", "footer", "aside", "figure", "noscript")

    def __init__(self):
        super().__init__()
        self.parts, self._p, self._skip = [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "p" and not self._skip:
            self._p += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "p":
            self._p = max(0, self._p - 1)
            self.parts.append("\n")

    def handle_data(self, data):
        if self._p and not self._skip:
            self.parts.append(data)


_JUNK = re.compile(r"\b(subscribe|sign in|sign up|log in|copyright|all rights reserved|download the app|follow us|newsletter|cookies?|"
                   r"already have an account|support quality journalism|read more)\b", re.I)


def _pib_text(raw: str) -> str:
    """PIB wraps everything in an ASP.NET form, so read the visible text of the release's content block instead."""
    raw = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw)          # drop CSS/JS first (the class name also appears in CSS)
    m = re.search(r'class="[^"]*innner-page-main-about-us-content-right-part', raw)
    block = raw[raw.find(">", m.start()) + 1:] if m else raw
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", block))).strip()
    for marker in ("Posted On:", "प्रविष्टि तिथि:"):                          # the release body starts after its date line
        j = text.find(marker)
        if j >= 0:
            return text[max(0, j - 300):]
    return text


def article_text(url: str) -> str:
    """Best-effort full text of an article ('' if it can't be read, e.g. paywalled)."""
    try:
        raw = _get(url, 1_500_000).decode("utf-8", "ignore")
        if "pib.gov.in" in url:
            return _pib_text(raw)[:TEXT_CHARS]
        page = _Page()
        page.feed(raw)
        paras = [re.sub(r"\s+", " ", html.unescape(x)).strip() for x in "".join(page.parts).split("\n")]
        return " ".join(p for p in paras if len(p.split()) > 5 and not _JUNK.search(p))[:TEXT_CHARS]
    except Exception:  # noqa: BLE001
        return ""


# ---------------- AI: summary + syllabus tags from the article text ----------------
class UpscStory(BaseModel):
    id: int = Field(description="The id of the story, exactly as given")
    summary: str = Field(description="4-6 plain-English sentences summarising the ARTICLE (not just the headline)")
    key_points: list[str] = Field(description="3-5 short bullet points taken from the article")
    tags: list[str] = Field(description="0-3 UPSC syllabus tags chosen ONLY from the allowed list; empty if not exam-relevant")
    topics: list[str] = Field(description="2-4 specific syllabus topics/keywords, e.g. 'Delimitation', 'Article 82', 'Monetary policy'")
    prelims_facts: list[str] = Field(description="0-4 crisp, verifiable facts that appear in the article (names, numbers, articles, schemes, places, dates)")
    mains_angle: str = Field(description="1-2 sentences: the dimensions / arguments an aspirant can use in a GS answer or essay")
    relevance: str = Field(description="UPSC exam relevance: high, medium or low")
    vocabulary: list[news_agent.Word] = Field(description="2-4 useful or less-common words/phrases from the article")


class UpscStories(BaseModel):
    stories: list[UpscStory]


def _enrich_chunk(chunk: list[dict], texts: dict[int, str]) -> dict[int, dict]:
    stories = "\n\n".join(
        f"<story id={it['id']}>\nHeadline: {it['title']}\nPublisher: {it['source']} ({it['section']})\n"
        f"Text type: {'FULL ARTICLE' if it['full_text'] else 'SHORT EXCERPT ONLY'}\nText: {texts[it['id']] or it['blurb']}\n</story>"
        for it in chunk)
    response = news_agent.generate(
        timeout=35,                # a normal batch takes ~8 s; a hung model should be skipped quickly
        contents=(
            "You are helping a UPSC Civil Services aspirant. For EVERY story below produce the requested fields.\n"
            "Rules: use ONLY facts found in the story text - never add outside facts, numbers or quotes. If the text type is "
            "SHORT EXCERPT ONLY, keep the summary short and begin it with 'Based on the excerpt:'. Write in English even if the text is Hindi. "
            "Prelims facts must be explicitly stated in the text. Any story whose relevance is high or medium MUST have at least one tag; "
            "use an empty tag list only for low relevance. Tags must come ONLY from this list: "
            + " | ".join(news_agent.SYLLABUS_TAGS) + ".\n\n" + stories),
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=UpscStories, max_output_tokens=32000),
    )
    if not response.text:
        raise RuntimeError("Gemini returned an empty result.")
    valid = {it["id"] for it in chunk}
    sections = {it["id"]: it["section"] for it in chunk}
    chunk_title = {it["id"]: it["title"] for it in chunk}
    out = {}
    for s in UpscStories.model_validate_json(response.text).stories:
        if s.id in valid:
            d = s.model_dump(exclude={"id", "topics", "prelims_facts", "mains_angle", "relevance"})
            rel = s.relevance.lower() if s.relevance.lower() in ("high", "medium", "low") else "medium"
            tags = news_agent.clean_tags(s.tags)
            if rel == "low":
                tags = []                                   # a story the model itself rates not exam-relevant gets no syllabus tag
            elif not tags:                                  # relevant but untagged: guess from the headline/topics, else from the section
                guess = _guess_tag(chunk_title[s.id] + " " + " ".join(s.topics)) or SECTION_DEFAULT.get(sections[s.id])
                tags = [guess] if guess else []
            d["tags"] = tags
            d["upsc"] = {"topics": s.topics[:4], "prelims_facts": s.prelims_facts[:4], "mains_angle": s.mains_angle, "relevance": rel}
            out[s.id] = d
    return out


def enrich(items: list[dict]) -> dict[int, dict]:
    """Read every article, then summarise. Sets it['full_text'] (True when the real article text was available)."""
    with ThreadPoolExecutor(6) as ex:
        fetched = list(ex.map(lambda it: article_text(it["url"]), items))
    texts = {}
    for it, t in zip(items, fetched):
        texts[it["id"]] = t
        it["full_text"] = len(t) >= 500
    chunks = [items[i:i + CHUNK] for i in range(0, len(items), CHUNK)]
    merged, errors = {}, []

    def run(chunk):
        try:
            return _enrich_chunk(chunk, texts)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
            return {}

    with ThreadPoolExecutor(3) as ex:
        for part in ex.map(run, chunks):
            merged.update(part)
    missing = [it for it in items if it["id"] not in merged]
    if missing:                    # a batch hit an overloaded model: try just those stories once more
        errors.clear()
        for i in range(0, len(missing), CHUNK):
            merged.update(run(missing[i:i + CHUNK]))
    if not merged and errors:
        raise errors[0]            # nothing worked: let the caller show the reason
    return merged
