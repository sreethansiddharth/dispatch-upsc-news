# Dispatch - your world news

Pick a **category** (Top stories, World, Politics, Business, Technology, Healthcare, Science, Sports,
Entertainment, Climate, Education) and optionally a **Country -> State -> City**. You get matching headlines
instantly, then Gemini adds a short summary, key points and a "New words" section (meaning + example sentences).

- Headlines: Google News RSS (free, no key). Locations: countriesnow.space (free, cached in `data/geo.json`).
- Summaries/vocabulary: Gemini. For Google News stories it only sees the headline (Google hides the real article link), so
  those summaries are short and headline-based. Every story also gets **UPSC syllabus tags** (GS1-GS4 / Essay), and the page
  has a **Syllabus filter**. Needs only a free Gemini key.
- **🎓 UPSC Desk** (second tab): India-focused stories straight from **The Hindu, The Indian Express and PIB** feeds, in desks
  (Editorials, Explained, National & Polity, International, Economy, Science & Environment, PIB Releases). These links are
  direct, so the app **reads the full article** and Gemini summarises *that text*, adds key points, syllabus tags, an exam-relevance
  rating, **Prelims facts** (only facts stated in the article) and a **Mains angle**. Each card shows "Full article" or
  "Excerpt only". PIB releases are in Hindi and are summarised in English. The agent can use these sources too
  (`upsc_desk` + `read_webpage`). Yojana/Kurukshetra have no feed; the page links to their official sites.
- If a city/state has too few recent stories, the page says so and fills in from the wider area (cards are marked).
- Results are cached for 3 hours (`CACHE_MINUTES`); the front page is pre-loaded each morning at `BRIEFING_HOUR`.
- If a Gemini model is overloaded or rate-limited, it retries and tries the next model automatically.

## 🎯 UPSC preparation tools

- **Concepts behind the news** (button on every story): the 2-3 *static* syllabus concepts a UPSC question on that news would
  test (e.g. "new Ramsar site" → Ramsar Convention, Montreux Record). Notes come **only from the concepts' Wikipedia articles**
  (fetched live, cached in `wiki_cache`), with practice questions that link the news to the concept, fact-checked against both
  sources. Cached per story in `concepts`. (`concepts.py`, `wiki.py`)
- **Quiz types** (Quiz desk → New quiz):
  - *Current affairs* — real dated news (as before).
  - *Current affairs + static concepts* — each news item paired with the static concept behind it; questions cite both.
  - *Static GK* — Polity, History, Geography, Economy, Environment, Science, and **Budget & Economic Survey**, written only
    from reference texts (Wikipedia / official documents) and fact-checked.
  - *Previous-year UPSC questions* — real questions from the official GS Paper I papers (see PYQ bank).
  - *My weak areas* — built from your Progress data.
  - **Match real UPSC papers** (on by default): real past questions are given to the writer as *style* examples and their
    subject mix is used as topic weightage.
- **PYQ bank** (`pyq.py`, Quiz desk → PYQ bank): downloads the official CSE Prelims GS-I papers listed on upsc.gov.in
  (2024-2026), transcribes the scanned papers with Gemini, tags subjects. **Answers are AI-derived** because UPSC's official keys
  are only online for a short time: two different models answer each question; agreement = "AI · 2 models agree", otherwise
  "AI · uncertain". Import an official key you saved (lines like `1 a`, `2-c`) and it replaces the AI answers ("Official UPSC
  answer key"). Run `python pyq.py [years]` or use the tab's button.
- **Progress** (Quiz desk → Progress): accuracy by topic and question type, score trend, **weak areas** (≥3 questions, <70%) with
  a *Practice my weak areas* quiz, and the real GS-I subject mix.
- **Budget & Survey desk** (UPSC Desk): the current Union Budget "Key features" and Economic Survey chapters from
  indiabudget.gov.in, summarised from the PDF text into notes (key numbers, Prelims facts, Mains angle). Built once at
  startup, cached in `documents`. (`docs.py`)
- **PIB in English**: the PIB desk now reads PIB's English release list (its RSS feed is Hindi-only).
- **Notes + Revision PDF**: add your own note to any story; *Account menu → Revision PDF* exports a month (or date range) of
  your tagged/annotated articles — grouped by your keywords or by syllabus tag — with summaries, key points, Prelims facts,
  Mains angle, the concepts you opened and your notes (`compile.py`, fpdf2 + bundled DejaVu fonts in `fonts/`).

**Still worth knowing:** AI-written notes and questions are grounded and fact-checked but can still be imperfect — verify
anything you'll memorise against the linked source; PYQ answers are AI-derived unless you import the official key; the
static library covers ~18 core topics per subject, not the whole syllabus; Yojana/Kurukshetra and the India Year Book are
not included.

## 🏷️ Your own keywords on articles

Tag any story with your own words (e.g. "Delimitation", "GS2 revision", "Essay ideas"):
- **On every card:** your keyword chips, **+ Keyword** (type one or several, comma-separated; suggestions come from the story's
  syllabus tags and UPSC topics plus keywords you already use), and **×** to remove one — with an **Undo** toast.
- **My keywords** (account menu, the "Your keywords" box in the sidebar, or click any chip): every keyword with its count;
  pick one to see all articles you tagged with it (summary, source, date, link), remove it from an article, **rename** it
  (renaming onto an existing keyword merges them) or **delete** it everywhere.
- **Agent:** ask "what have I tagged Delimitation?" and it lists those articles.
- Keywords are private to your account, stored on the `user_articles` documents in MongoDB (max 12 per article, 40 chars each).

## 📝 Quiz agent (UPSC-level GK from real news)

Open **Quizzes** in the top bar (or ask the chat agent, e.g. "give me a 20-question monthly quiz on economy and IR").
- **Customisable:** timeline (1 week, 1 month, 2/3/6 months, 1 year or custom dates up to a year), number of questions (5-50),
  question types (single-answer MCQ, UPSC statement-based, match the pairs, true/false), topics (10 UPSC areas), difficulty
  (easy / moderate / UPSC Prelims level) and time limit (0 = untimed; default ≈1.2 min per question).
- **Grounded in real data:** the agent searches real, dated Indian news across the whole period (plus stored full-text
  articles), writes questions only from those reports, then a separate fact-check pass drops any question whose answer isn't
  supported by its source, that is ambiguous, too local/trivial, or repeats a news event. For statement and match questions the
  server computes the answer key from which statements are true. Every answer in the review links to its source article and date.
- **Taking a quiz:** timer, question palette, mark-for-review, keyboard shortcuts; answers stay on the server until you submit,
  and an attempt can be resumed. Results show score, UPSC marks (+2 / −0.66), topic breakdown, explanations and sources.
- **Schedule:** switch on weekly, monthly, 2-, 3-, 6-monthly or yearly quizzes (each with its own questions/minutes); they are
  prepared automatically while the server runs and show a badge on the Quizzes button.
- Stored in MongoDB: `quizzes`, `quiz_attempts`, `quiz_schedules`. A quiz takes about 1-3 minutes to prepare.
- **Notifications** use [react-hot-toast](https://react-hot-toast.com): a "Preparing your quiz" toast that turns into
  "Your quiz is ready" (with a Start button) or an error, scheduled-quiz alerts, 5-minute / 1-minute timer warnings,
  "Time's up", your score, and confirmations. The page is plain JavaScript, so React + react-hot-toast are bundled into
  `static/toast.js` (exposes `window.dtoast`). To change the toasts, edit `frontend/toast-entry.jsx` and rebuild:
  `cd frontend && npm install && npm run build`.

## Accounts and MongoDB

You must sign in (`/login`: sign in / create account). Everything is stored in MongoDB (database `dispatch`):

| Collection | What it holds |
|---|---|
| `users` | email, name, **scrypt-hashed** password |
| `sessions` | logins (only a hash of the cookie token; auto-expire) |
| `activity` | sign-ins/outs, page views, searches, refreshes, articles opened, agent messages |
| `articles` | every article fetched, with its AI summary + vocabulary (shared) |
| `user_articles` | which articles each user saw / opened |
| `conversations` | every agent chat: messages, tools the agent used, page actions |

**My history** (avatar menu, top right) shows your activity, articles and chats; chats can be reopened or deleted.
Each user only ever sees their own data. Security: HttpOnly + SameSite cookies, failed-login throttling (6 tries / 15 min),
cross-site request blocking. Set `SIGNUP_CODE` or `ALLOW_SIGNUP=0` to control who can register.

Database: the default `MONGODB_URI=mongodb://localhost:27017` uses a local MongoDB. For a hosted app use a free
MongoDB Atlas cluster and paste its connection string into `MONGODB_URI`.

## Agent, search and themes

- **✨ Ask Dispatch** (bottom-right) is a chat agent on the same Gemini key. It can search news on any topic, find articles
  related to a story on your page, fetch headlines for any category/place, read a publisher article URL you paste
  (private/local addresses are blocked), explain words, and **change the page**. It only cites links its tools returned.
- **Search box** (top right) shows free-text results as cards with summaries and vocabulary.
- **Light/dark toggle** (🌙/☀️) follows your system until you click it; your choice is remembered.
- Shareable links: `/?cat=sports&country=India&state=Maharashtra&city=Mumbai`, `/?q=climate+summit`, `/?theme=light`.

## Run locally

Put `GEMINI_API_KEY=...` in `.env` (see `.env.example`), make sure MongoDB is running, then:

```powershell
cd c:\Users\sreet\Downloads\News
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app:app --host 127.0.0.1 --port 8000
```
Open http://localhost:8000 and create an account. For your phone on the same Wi-Fi, use `--host 0.0.0.0` and your PC's IP.
Restart the server after changing `.env` or the code.

## Host it

Any host that runs Docker or Python works (Render, Railway, Fly.io, a VPS). Set the variables from `.env.example`
in the host's dashboard (`MONGODB_URI` from Atlas, `COOKIE_SECURE=1`, ideally a `SIGNUP_CODE`); start command:
`uvicorn app:app --host 0.0.0.0 --port $PORT --proxy-headers`. Never commit `.env`.

## Known limits
- Ambiguous place names can match unrelated stories (e.g. people named Austin).
- Google News links open the article through Google's redirect; summaries come from headlines only.
- Google may briefly rate-limit (429) if you click around very fast; the app retries and caches.
- No password-reset by email yet (accounts are email + password only).
- Failed-login throttling is kept in memory, so it resets when the server restarts.
