"""Revision PDF: your tagged / annotated articles for a period, grouped by your keywords or by UPSC syllabus tag.

For each article: title, source, date and link, your note, the summary, key points, Prelims facts, Mains angle, the static
concepts behind it (if you opened "Concepts" on it) and your keywords. Built with fpdf2 and the bundled DejaVu fonts
(free licence, include the ₹ sign). Characters the fonts can't draw (e.g. Devanagari) are left out rather than garbled.
"""
from datetime import date, datetime, timedelta
from pathlib import Path

from fontTools.ttLib import TTFont
from fpdf import FPDF
from fpdf.enums import XPos, YPos

import db
import news_agent

FONTS = Path(__file__).parent / "fonts"
FONT_ZIP = "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.zip"
FONT_FILES = ["DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf",
              "DejaVuSansMono.ttf", "LICENSE"]
INK, MUTE, RED, BLUE, LINE = (18, 18, 18), (106, 102, 92), (200, 16, 46), (27, 77, 224), (217, 212, 199)
_cmap = None


def ensure_fonts():
    """Download the free DejaVu fonts if they aren't here yet (they're fetched at deploy time, not stored in git)."""
    if all((FONTS / f).exists() for f in FONT_FILES):
        return
    import io
    import urllib.request
    import zipfile
    FONTS.mkdir(exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(FONT_ZIP, headers={"User-Agent": "DispatchStudyApp/1.0"}), timeout=120) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    for name in z.namelist():
        if name.split("/")[-1] in FONT_FILES:
            (FONTS / name.split("/")[-1]).write_bytes(z.read(name))


def _supported() -> set:
    global _cmap
    ensure_fonts()
    if _cmap is None:
        _cmap = set(TTFont(str(FONTS / "DejaVuSans.ttf"))["cmap"].getBestCmap()) & set(TTFont(str(FONTS / "DejaVuSerif.ttf"))["cmap"].getBestCmap())
    return _cmap


def clean(text) -> str:
    ok = _supported()
    s = "".join(ch if ord(ch) in ok or ch in "\n\t" else "" for ch in str(text or ""))
    return " ".join(s.split()) if "\n" not in s else s.strip()


class PDF(FPDF):
    def __init__(self, title: str, period: str):
        ensure_fonts()
        super().__init__(format="A4")
        self.doc_title, self.period = title, period
        self.add_font("Sans", "", str(FONTS / "DejaVuSans.ttf"))
        self.add_font("Sans", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
        self.add_font("Sans", "I", str(FONTS / "DejaVuSans-Oblique.ttf"))
        self.add_font("Serif", "", str(FONTS / "DejaVuSerif.ttf"))
        self.add_font("Serif", "B", str(FONTS / "DejaVuSerif-Bold.ttf"))
        self.add_font("Mono", "", str(FONTS / "DejaVuSansMono.ttf"))
        self.set_auto_page_break(True, margin=18)
        self.set_margins(18, 16, 18)

    def header(self):
        if self.page_no() == 1:
            return
        self.set_font("Mono", size=7)
        self.set_text_color(*MUTE)
        self.cell(0, 5, clean(f"DISPATCH · REVISION NOTES · {self.period}").upper(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*INK)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(4)

    def footer(self):
        self.set_y(-12)
        self.set_font("Mono", size=7)
        self.set_text_color(*MUTE)
        self.cell(0, 5, f"{self.page_no()}", align="C")

    # --- building blocks ---
    def label(self, text, color=MUTE):
        self.set_font("Mono", size=7)
        self.set_text_color(*color)
        self.cell(0, 5, clean(text).upper(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def para(self, text, size=9.5, style="", color=INK, font="Sans", h=4.8):
        t = clean(text)
        if not t:
            return
        self.set_font(font, style, size)
        self.set_text_color(*color)
        self.multi_cell(0, h, t, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def bullets(self, items, size=9, color=INK):
        self.set_font("Sans", "", size)
        self.set_text_color(*color)
        for it in items or []:
            t = clean(it)
            if t:
                x = self.get_x()
                self.cell(4, 4.6, "•")
                self.multi_cell(0, 4.6, t, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                self.set_x(x)


def _in_range(row, start: date, end: date) -> bool:
    d = news_agent.local_date(row.get("published")) or (row.get("last_seen") and row["last_seen"].astimezone(news_agent.TZ).date())
    return bool(d and start <= d <= end)


def gather(user_id, start: date, end: date, scope: str) -> list[dict]:
    d = db.database()
    flt = {"user_id": user_id}
    if scope != "all":
        flt["$or"] = [{"keywords.0": {"$exists": True}}, {"note": {"$nin": [None, ""]}}]
    rows = [r for r in d.user_articles.find(flt) if _in_range(r, start, end)]
    ids = [r["article_id"] for r in rows]
    arts = {a["_id"]: a for a in d.articles.find({"_id": {"$in": ids}})}
    cons = {c["_id"]: c for c in d.concepts.find({"_id": {"$in": ids}})}
    out = []
    for r in rows:
        a = arts.get(r["article_id"], {})
        out.append({"title": r.get("title") or a.get("title", ""), "source": r.get("source") or a.get("source", ""),
                    "url": r.get("url") or a.get("url", ""), "published": r.get("published") or a.get("published"),
                    "keywords": r.get("keywords", []), "note": r.get("note", ""), "ai": a.get("ai") or {},
                    "concepts": (cons.get(r["article_id"]) or {}).get("concepts", [])})
    out.sort(key=lambda x: x["published"] or "")
    return out


def build_pdf(user_id, user_name: str, start: date, end: date, group: str = "keywords", scope: str = "tagged") -> tuple[bytes, int]:
    items = gather(user_id, start, end, scope)
    groups: dict[str, list] = {}
    for it in items:
        keys = (it["keywords"] or ["Untagged"]) if group == "keywords" else ((it["ai"].get("tags") or ["Not syllabus-tagged"])[:1])
        for k in keys:
            groups.setdefault(k, []).append(it)
    order = sorted(groups, key=lambda k: (k in ("Untagged", "Not syllabus-tagged"), k.lower()))
    period = f"{start.strftime('%d %b %Y')} – {end.strftime('%d %b %Y')}"
    pdf = PDF("Revision notes", period)

    # cover
    pdf.add_page()
    pdf.ln(30)
    pdf.set_font("Serif", "B", 34)
    pdf.set_text_color(*INK)
    pdf.cell(0, 14, "Dispatch", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_draw_color(*RED)
    pdf.set_line_width(0.8)
    pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.l_margin + 40, pdf.get_y() + 1)
    pdf.ln(8)
    pdf.para("Revision notes", size=20, font="Serif", style="B", h=9)
    pdf.para(period, size=12, color=MUTE, h=7)
    pdf.ln(6)
    pdf.para(f"Prepared for {user_name} · generated {datetime.now(news_agent.TZ).strftime('%d %b %Y, %H:%M')}", size=9, color=MUTE)
    pdf.para(f"{len(items)} article{'s' if len(items) != 1 else ''} · grouped by "
             f"{'your keywords' if group == 'keywords' else 'UPSC syllabus tag'} · "
             f"{'only articles you tagged or annotated' if scope != 'all' else 'every article you viewed'}", size=9, color=MUTE)
    pdf.ln(10)
    pdf.label("Contents")
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.2)
    for k in order:
        pdf.para(f"{k}  ·  {len(groups[k])}", size=10.5, font="Serif", h=6)
    if not items:
        pdf.ln(6)
        pdf.para("Nothing to compile for this period yet. Tag stories with your own keywords or add notes to them, then export again.",
                 size=10, color=MUTE)

    for k in order:
        pdf.add_page()
        pdf.label("Section", RED)
        pdf.para(k, size=20, font="Serif", style="B", h=9)
        pdf.set_draw_color(*INK)
        pdf.set_line_width(0.6)
        pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.w - pdf.r_margin, pdf.get_y() + 1)
        pdf.ln(5)
        for it in groups[k]:
            ai, up = it["ai"], (it["ai"].get("upsc") or {})
            d = news_agent.local_date(it["published"])
            pdf.label(" · ".join(x for x in [it["source"], d.strftime("%d %b %Y") if d else "", ", ".join(ai.get("tags") or [])] if x))
            pdf.para(it["title"], size=13, font="Serif", style="B", h=6)
            if it["url"].startswith("http"):
                pdf.set_font("Sans", "", 7.5)
                pdf.set_text_color(*BLUE)
                pdf.cell(0, 4.5, clean(it["url"])[:110], link=it["url"], new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            if it["note"]:
                pdf.ln(1)
                pdf.set_fill_color(255, 243, 220)
                pdf.set_font("Sans", "I", 9.5)
                pdf.set_text_color(*INK)
                pdf.multi_cell(0, 4.8, clean("My note: " + it["note"]), fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(1)
            pdf.para(ai.get("summary", ""), size=9.5)
            if ai.get("key_points"):
                pdf.ln(1)
                pdf.label("Key points")
                pdf.bullets(ai["key_points"])
            if up.get("prelims_facts"):
                pdf.ln(1)
                pdf.label("Prelims facts", RED)
                pdf.bullets(up["prelims_facts"])
            if up.get("mains_angle"):
                pdf.ln(1)
                pdf.label("Mains angle", RED)
                pdf.para(up["mains_angle"], size=9, color=MUTE)
            for c in it["concepts"]:
                pdf.ln(1)
                pdf.label(f"Static concept · {c.get('name', '')} (Wikipedia: {c.get('title', '')})", BLUE)
                pdf.bullets(c.get("notes", [])[:5], size=8.5)
            if it["keywords"]:
                pdf.ln(1)
                pdf.label("My keywords: " + "  ".join("#" + x for x in it["keywords"]))
            pdf.ln(3)
            pdf.set_draw_color(*LINE)
            pdf.set_line_width(0.2)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
            pdf.ln(4)
    return bytes(pdf.output()), len(items)


def month_range(month: str) -> tuple[date, date]:
    """'2026-11' -> (1 Nov, 30 Nov)."""
    y, m = map(int, month.split("-"))
    start = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return start, nxt - timedelta(days=1)
