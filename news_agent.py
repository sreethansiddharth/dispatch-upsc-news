"""News engine.

  collect()  - pulls headlines from Google News RSS for a category + place (city -> state -> country
               -> world, widening only if there are too few local stories). Instant, no AI.
  enrich()   - Gemini writes a short summary, key points and vocabulary for those headlines.

Links always come from the feed, never from the model.
"""
import html
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

NUM_ARTICLES = int(os.getenv("NUM_ARTICLES", "10"))
# Tried in order when a model is overloaded (503), rate-limited (429) or retired (404).
MODEL_CHAIN = list(dict.fromkeys(filter(None, [
    os.getenv("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-flash-latest",
])))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}

# id, label, icon, Google News section (or None), search terms
CATEGORIES = [
    ("top", "Top stories", "🔥", None, ""),
    ("upsc", "UPSC Desk", "🎓", None, ""),
    ("world", "World", "🌍", "WORLD", "international OR world"),
    ("politics", "Politics", "🏛️", None, "politics OR government OR election"),
    ("business", "Business", "💼", "BUSINESS", "business OR economy OR markets"),
    ("technology", "Technology", "💻", "TECHNOLOGY", "technology OR tech"),
    ("health", "Healthcare", "🩺", "HEALTH", "health OR healthcare OR medicine"),
    ("science", "Science", "🔬", "SCIENCE", "science OR research"),
    ("sports", "Sports", "🏅", "SPORTS", "sports"),
    ("entertainment", "Entertainment", "🎬", "ENTERTAINMENT", "entertainment OR movies OR music"),
    ("climate", "Climate", "🌱", None, "climate OR environment OR weather"),
    ("education", "Education", "🎓", None, "education OR school OR university"),
]
CAT = {c[0]: {"id": c[0], "label": c[1], "icon": c[2], "topic": c[3], "terms": c[4]} for c in CATEGORIES}


# ---------------- headlines ----------------
def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _fetch_feed(url: str) -> list[dict]:
    """Fetch one RSS feed; politely retry when Google answers 429."""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                root = ET.fromstring(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(2 + attempt * 3)
                continue
            return []
        except Exception:  # noqa: BLE001
            return []
    out = []
    for it in root.iter("item"):
        source = _text(it.findtext("source"))
        title = _text(it.findtext("title"))
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        link = (it.findtext("link") or "").strip()
        if not title or not link.startswith("http"):
            continue
        try:
            published = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc).isoformat()
        except Exception:  # noqa: BLE001
            published = None
        related = [t for t in (_text(x) for x in re.findall(r"<li>(.*?)</li>", html.unescape(it.findtext("description") or ""), re.S))
                   if t and t.lower() not in title.lower()][:3]
        out.append({"title": title, "source": source or "News", "url": link, "published": published, "related": related})
    return out


TZ = ZoneInfo(os.getenv("TZ_NAME", "UTC"))


def local_date(iso: str | None):
    """The calendar date (in the app's timezone) of an ISO timestamp, or None."""
    try:
        return datetime.fromisoformat(iso).astimezone(TZ).date()
    except (TypeError, ValueError):
        return None


def search(query: str, iso2: str | None = None, when: str = "7d", limit: int = 10) -> list[dict]:
    """Free-text Google News search (any topic, any place).
    A query that already has after:/before: date operators is used as-is; otherwise `when` (1d, 7d, 30d, 1y) limits recency."""
    if not re.search(r"\b(?:after|before):\d", query):
        query = f"{query} when:{when}"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&{_edition(iso2)}"
    return _fetch_feed(url)[:limit]


def search_on_day(query: str, iso2: str | None, day: str, limit: int = 15) -> list[dict]:
    """Articles published on ONE calendar day (app timezone). Google's date operators are coarse and timezone-fuzzy,
    so ask for the day before/after too and keep only articles whose local date is exactly `day`.
    Raises ValueError if `day` is not YYYY-MM-DD."""
    d = date.fromisoformat(day)
    def window(k: int) -> list[dict]:         # one-day windows: a wide window is swamped by the newest day (Google returns <=100)
        a = d + timedelta(days=k)
        return search(f"{query} after:{a} before:{a + timedelta(days=1)}", iso2, limit=100)

    with ThreadPoolExecutor(3) as ex:          # the three windows are independent, so fetch them at the same time
        results = list(ex.map(window, (0, -1, 1)))
    out, seen = [], set()
    for items in results:
        for it in items:
            if local_date(it["published"]) == d and it["url"] not in seen:
                seen.add(it["url"])
                out.append(it)
    return out[:limit]


def collect_search(query: str, country: str = "", iso2: str | None = None, place: str = "", day: str = "") -> dict:
    """Items for the page when the user searches by free text (optionally for one day).
    Without a day it widens the time window if results are thin."""
    q = f"{query} {place}".strip()
    passes = [lambda: search_on_day(q, iso2, day, NUM_ARTICLES * 2)] if day else \
             [lambda w=w: search(q, iso2, w, NUM_ARTICLES * 2) for w in ("2d", "7d", "30d")]
    items, seen = [], set()
    for run in passes:
        for it in run():
            key = re.sub(r"\W+", "", it["title"].lower())[:80]
            if key not in seen:
                seen.add(key)
                it["level"] = "search"
                items.append(it)
        if len(items) >= NUM_ARTICLES:
            break
        time.sleep(0.4)
    items = items[:NUM_ARTICLES]
    for i, it in enumerate(items):
        it["id"] = i
    return {"items": items, "counts": {"search": len(items)}, "requested_level": "search"}


def _edition(iso2: str | None) -> str:
    gl = (iso2 or "US").upper()
    return f"hl=en&gl={gl}&ceid={gl}:en"


# Word-start patterns a search-sourced story must match to count as being about the category.
# (Google's search loosens terms for small places, so we verify relevance ourselves.)
_TOPIC_WORDS = {
    "politics": r"politic|govern|minister|election|elect\b|vote|voter|poll|parliament|assembly|senate|congress|president|party|lawmaker|cabinet|campaign|bjp|democra|diplomat|sanction|mla|\bmp\b|chief minister|opposition|legislat|policy|\bbill\b|court|treaty|summit|council|mayor|panchayat|municipal|civic",
    "business": r"business|econom|market|stock|sensex|nifty|trade|compan|bank|invest|price|inflation|startup|revenue|profit|gdp|\btax|industr|share|financ|earning|\bipo\b|jobs|merger|export|import|retail|loan|budget|rupee|dollar|oil|crypto",
    "technology": r"tech|\bai\b|artificial|software|\bapp\b|apps\b|cyber|digital|robot|\bchip|semiconductor|smartphone|google|apple|microsoft|internet|\bdata\b|5g|gadget|computer|cloud|openai|nvidia|startup|online|device|laptop|electric vehicle|\bev\b|satellite|drone|hack|malware|gaming|meta\b|amazon|samsung",
    "health": r"health|hospital|doctor|medic|disease|patient|vaccin|cancer|virus|covid|surgery|surgeon|clinic|nurse|drug|pharma|mental|diabet|outbreak|wellness|treatment|epidemic|cardiac|heart|dengue|malaria|\btb\b|nutrition|fitness|obesity|infection|symptom|therapy|ayush|blood|pregnan|dental|aids\b|flu\b",
    "science": r"scien|research|study|studies|scientist|space|nasa|isro|astronom|physic|biolog|discover|species|quantum|laborator|satellite|telescope|experiment|fossil|planet|moon|mars|genom|chemis|engineer|innovation|archaeolog|dinosaur|particle",
    "sports": r"sport|match|cricket|football|soccer|goal|tournament|league|\bcup\b|\bwin|olympic|team|player|tennis|coach|\bipl\b|fifa|medal|champion|score|\bgame|season|hockey|athlet|badminton|race|f1|racing|squad|stadium|wicket|kabaddi|boxing|golf|rugby|nba|nfl|t20|odi|test series|fixture",
    "entertainment": r"film|movie|actor|actress|music|song|bollywood|hollywood|series|\bshow\b|album|celebrit|box office|trailer|concert|netflix|director|festival|\bstar\b|singer|theatre|theater|cinema|tv\b|streaming|web series|award|oscar|grammy|dance|comedy|celeb|ott\b|release",
    "climate": r"climate|weather|rain|flood|storm|cyclone|heat|temperature|pollution|emission|environment|wildlife|forest|carbon|drought|monsoon|earthquake|wildfire|renewable|green|air quality|snow|fog|tsunami|glacier|sea level|biodiversity|solar|waste|plastic|tiger|elephant|river",
    "education": r"educat|school|student|universit|college|exam|teacher|campus|scholarship|curriculum|admission|academic|\bboard\b|learning|degree|class\b|result|syllabus|tuition|literacy|principal|\bneet\b|\bjee\b|\bcbse\b|institute|varsity",
}


def _on_topic(item: dict, category: str) -> bool:
    pat = _TOPIC_WORDS.get(category)
    if not pat:
        return True  # top stories / world: no keyword check
    return bool(re.search(r"\b(?:" + pat + r")", _norm(item["title"])))


def _urls(cat: dict, level: str, place: str, iso2: str | None, country: str) -> list[tuple[str, bool]]:
    """(feed URL, must-mention-the-place) pairs for one level, most precise first."""
    if level in ("city", "state"):
        q = f"({cat['terms']}) {place}" if cat["terms"] else place
        return [(f"https://news.google.com/rss/search?q={urllib.parse.quote(q + ' when:' + w)}&{_edition(iso2)}", True) for w in ("2d", "7d")]
    out = []
    if level == "country" and cat["terms"]:      # stories that actually mention the country...
        q = f"({cat['terms']}) \"{country}\" when:2d"
        out.append((f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&{_edition(iso2)}", True))
    ed = _edition(iso2 if level == "country" else None)   # ...then fill from that country's edition
    if cat["topic"]:
        out.append((f"https://news.google.com/rss/headlines/section/topic/{cat['topic']}?{ed}", False))
    elif level == "world" and cat["terms"]:
        out.append((f"https://news.google.com/rss/search?q={urllib.parse.quote('(' + cat['terms'] + ') when:2d')}&{ed}", False))
    elif not cat["terms"]:
        out.append((f"https://news.google.com/rss?{ed}", False))
    elif not out:
        out.append((f"https://news.google.com/rss/search?q={urllib.parse.quote('(' + cat['terms'] + ') ' + country + ' when:2d')}&{ed}", False))
    return out


_ALIASES = {
    "united states": ["u.s.", "us", "usa", "america", "american"],
    "united kingdom": ["uk", "britain", "british", "england", "scotland", "wales"],
    "russia": ["russian", "moscow"], "south korea": ["korea", "korean", "seoul"], "north korea": ["korea", "korean"],
    "united arab emirates": ["uae", "dubai", "abu dhabi"], "czech republic": ["czechia", "czech"],
    "netherlands": ["dutch"], "china": ["chinese", "beijing"], "japan": ["japanese", "tokyo"], "india": ["indian"],
}


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def _mentions(item: dict, name: str) -> bool:
    names = [_norm(name)] + _ALIASES.get(_norm(name), [])
    text = _norm(item["title"] + " " + " ".join(item["related"]))
    return any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text) for n in names)


def collect(category: str, country: str = "", iso2: str | None = None, state: str = "", city: str = "") -> dict:
    cat = CAT.get(category) or CAT["top"]
    levels = []
    if city:
        levels.append(("city", city, f'"{city}" {country}'.strip()))
    if state:
        levels.append(("state", state, f'"{state}" {country}'.strip()))
    levels.append(("country", country, country) if country else ("world", "", ""))

    items, seen, counts = [], set(), {}
    for level, name, place in levels:
        for url, must_mention in _urls(cat, level, place, iso2, country):
            for it in _fetch_feed(url):
                if must_mention and not _mentions(it, name):
                    continue
                if "/rss/search" in url and not _on_topic(it, category):
                    continue
                key = re.sub(r"\W+", "", it["title"].lower())[:80]
                if key in seen:
                    continue
                seen.add(key)
                it["level"] = level
                items.append(it)
                counts[level] = counts.get(level, 0) + 1
                if len(items) >= NUM_ARTICLES:
                    break
            if len(items) >= NUM_ARTICLES:
                break
            time.sleep(0.4)
        if len(items) >= NUM_ARTICLES:
            break
    for i, it in enumerate(items):
        it["id"] = i
    most_local = levels[0][0]
    return {"items": items, "counts": counts, "requested_level": most_local}


# ---------------- UPSC syllabus tags (shared by every story) ----------------
SYLLABUS_TAGS = [
    "GS1 · History & Culture", "GS1 · Geography", "GS1 · Society",
    "GS2 · Polity & Constitution", "GS2 · Governance", "GS2 · Social Justice", "GS2 · International Relations",
    "GS3 · Economy", "GS3 · Agriculture", "GS3 · Science & Tech", "GS3 · Environment & Ecology", "GS3 · Internal Security", "GS3 · Disaster Management",
    "GS4 · Ethics & Integrity", "Essay",
]


def clean_tags(tags) -> list[str]:
    """Keep only valid syllabus tags (the model is asked to pick from the list, but never trust it blindly)."""
    lookup = {t.lower(): t for t in SYLLABUS_TAGS}
    out = []
    for t in tags or []:
        k = lookup.get(str(t).strip().lower())
        if k and k not in out:
            out.append(k)
    return out[:3]


# ---------------- AI enrichment ----------------
_client = None


_client_lock = threading.Lock()


def get_client() -> genai.Client:
    """One shared client. Creation is locked: parallel requests creating several clients at once made one get closed mid-request."""
    global _client
    with _client_lock:
        return _get_client_locked()


def _get_client_locked() -> genai.Client:
    global _client
    if _client is None:
        # reads GEMINI_API_KEY (or GOOGLE_API_KEY); v1beta is where the current models live
        # One attempt per call with a 60 s limit: we do our own retries/model fallback in generate(), and the SDK's
        # hidden retries on top of ours are what turned a brief Google overload into minutes of waiting.
        _client = genai.Client(http_options=types.HttpOptions(
            api_version="v1beta", timeout=60_000, retry_options=types.HttpRetryOptions(attempts=1)))
    return _client


def _retryable(e: Exception) -> bool:
    """Overload / quota / retired-model API errors, and network timeouts, are worth trying another model for."""
    if isinstance(e, genai_errors.APIError):
        return getattr(e, "code", None) in (404, 429, 500, 503, 504)
    return any(c.__name__ in ("TimeoutException", "TransportError") for c in type(e).__mro__)


def is_timeout(e: Exception) -> bool:
    return any(c.__name__ == "TimeoutException" for c in type(e).__mro__)


def generate(contents, config, timeout: int = 40):
    """generate_content with automatic fallback to the next model when one is overloaded, rate-limited, retired or
    too slow. Every attempt is capped at `timeout` seconds so a hung model fails fast instead of eating a minute."""
    config = config.model_copy(update={"http_options": types.HttpOptions(
        timeout=timeout * 1000, retry_options=types.HttpRetryOptions(attempts=1))})
    last = None
    start = time.time()
    for attempt in range(3):                       # if every model is busy at once, wait briefly and go around again
        for model in MODEL_CHAIN:
            if last and time.time() - start > 75:  # never keep the user waiting for minutes
                raise last
            t0 = time.time()
            try:
                resp = get_client().models.generate_content(model=model, contents=contents, config=config)
                print(f"[gemini] {model} ok in {time.time() - t0:.1f}s (round {attempt + 1})")
                return resp
            except Exception as e:  # noqa: BLE001 - classified below
                print(f"[gemini] {model} failed after {time.time() - t0:.1f}s: {getattr(e, 'code', type(e).__name__)} (round {attempt + 1})")
                if not _retryable(e):
                    raise
                last = e
        if attempt < 2:
            time.sleep(2 * (attempt + 1))          # 2s, 4s
    raise last or RuntimeError("No Gemini model is configured.")


class Word(BaseModel):
    word: str
    part_of_speech: str
    meaning: str = Field(description="Simple definition")
    usage_examples: list[str] = Field(description="2 new example sentences showing how the word is used")


class Story(BaseModel):
    id: int = Field(description="The id of the story, exactly as given")
    summary: str = Field(description="2-4 plain-English sentences")
    key_points: list[str] = Field(description="2-3 short bullet points")
    tags: list[str] = Field(description="0-3 UPSC syllabus tags chosen ONLY from the allowed list; empty if the story is not exam-relevant")
    vocabulary: list[Word] = Field(description="2-4 useful or less-common words/phrases from this story")


class Stories(BaseModel):
    stories: list[Story]


def enrich(items: list[dict], category_label: str, place: str) -> dict[int, dict]:
    stories = "\n\n".join(
        f"<story id={it['id']}>\nHeadline: {it['title']}\nPublisher: {it['source']}\n"
        + ("Related headlines: " + " | ".join(it["related"]) + "\n" if it["related"] else "")
        + "</story>"
        for it in items
    )
    response = generate(
        timeout=45,
        contents=(
            f"Category: {category_label}. Place: {place or 'worldwide'}.\n"
            "For EVERY story below write a summary, key points and vocabulary for a reader who wants to learn from the news.\n"
            "You only have the headline (and sometimes related headlines), not the article. So: explain what the headline "
            "says and add only widely-known background you are confident about. Never invent names, numbers, quotes or "
            "events. If the headline is thin, keep the summary short and say what is not yet known.\n"
            "Vocabulary: words or phrases a learner might not know (taken from the headline's language or the topic), each "
            "with a simple meaning and two NEW example sentences showing how it is used.\n"
            "Also tag each story with 0-3 UPSC syllabus tags chosen ONLY from: " + " | ".join(SYLLABUS_TAGS)
            + ". Use an empty list if it is not relevant to the UPSC syllabus.\n\n" + stories
        ),
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=Stories,
            max_output_tokens=32000,
        ),
    )
    if not response.text:
        raise RuntimeError("Gemini returned an empty result (the request may have been blocked).")
    parsed = Stories.model_validate_json(response.text)
    valid = {it["id"] for it in items}
    out = {}
    for s in parsed.stories:
        if s.id in valid:
            d = s.model_dump(exclude={"id"})
            d["tags"] = clean_tags(s.tags)
            out[s.id] = d
    return out
