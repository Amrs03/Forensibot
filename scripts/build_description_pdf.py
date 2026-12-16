"""Render DESCRIPTION.md to DESCRIPTION.pdf (component 04 must be two pages at most)."""
import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
st = getSampleStyleSheet()
body = ParagraphStyle("b", parent=st["Normal"], fontSize=8.3, leading=10.4, spaceAfter=2.5)
bullet = ParagraphStyle("bl", parent=body, leftIndent=9, bulletIndent=0)
h1 = ParagraphStyle("h1", parent=st["Title"], fontSize=15, leading=18, spaceAfter=3)
h2 = ParagraphStyle("h2", parent=st["Heading2"], fontSize=10.2, leading=12, spaceBefore=4, spaceAfter=2)
cell = ParagraphStyle("c", parent=body, fontSize=7.6, leading=9.2, spaceAfter=0)


def inline(s):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`(.+?)`", r'<font face="Courier" size="7.4">\1</font>', s)
    s = re.sub(r"\*(.+?)\*", r"<i>\1</i>", s)
    return s


def build(md: Path, out: Path):
    story, rows = [], []

    def flush():
        nonlocal rows
        if rows:
            t = Table([[Paragraph(inline(c.strip()), cell) for c in r] for r in rows],
                      colWidths=[38 * mm, 142 * mm], repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
            story.extend([t, Spacer(1, 3)])
            rows = []

    for line in md.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            if set(line.replace("|", "").strip()) <= set("-: "):
                continue
            rows.append(line.strip().strip("|").split("|"))
            continue
        flush()
        if not line.strip():
            continue
        if line.startswith("# "):
            story.append(Paragraph(inline(line[2:]), h1))
        elif line.startswith("## "):
            story.append(Paragraph(inline(line[3:]), h2))
        elif line.startswith("- "):
            story.append(Paragraph(inline(line[2:]), bullet, bulletText="•"))
        else:
            story.append(Paragraph(inline(line), body))
    flush()
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=11 * mm, bottomMargin=11 * mm,
                            title="ForensiBot technical description")
    doc.build(story)
    return doc.page


if __name__ == "__main__":
    pages = build(ROOT / "DESCRIPTION.md", ROOT / "DESCRIPTION.pdf")
    print("pages:", pages)
    sys.exit(0 if pages <= 2 else 1)
