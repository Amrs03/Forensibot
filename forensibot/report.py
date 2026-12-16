"""PDF case report (reportlab). Quality triage only."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Dict

import cv2
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import imaging

QUEUE_LABEL = {"specialist_review": "Specialist review", "manual_review": "Manual review", "recapture": "Re-capture"}


def _thumb(path: Path, out: Path) -> Path:
    img = imaging.load_gray(path)
    h, w = img.shape
    s = 260.0 / max(h, w)
    small = cv2.resize(img, (max(int(w * s), 1), max(int(h * s), 1)), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(out), small)
    return out


def build_report(state: Dict[str, Any], out_dir: Path, version: int, model: str, scorer: str) -> Path:
    case = state["case"]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / ("%s_report_v%d.pdf" % (case["case_id"], version))
    st = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm,
                            title="ForensiBot case report %s" % case["case_id"])
    story = [Paragraph("ForensiBot: image-quality triage report", st["Title"]),
             Paragraph("Case %s &middot; report version %d &middot; generated %s UTC" % (
                 case["case_id"], version, dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")), st["Normal"]),
             Spacer(1, 4 * mm),
             Paragraph("<b>Scope.</b> This report judges the quality of <i>images</i> only. It does not identify "
                       "anyone, compare prints or declare matches. Nothing here is final until a human examiner "
                       "approves it.", st["Normal"]),
             Spacer(1, 3 * mm),
             Paragraph("Submitted by: %s &middot; Reviewer: %s &middot; Authorization: %s &middot; Model: %s &middot; "
                       "Scorer: %s" % (case.get("submitted_by", "-"), case.get("reviewer_email", "-"),
                                       (case.get("authorization") or {}).get("reference", "-"), model, scorer),
                       st["Normal"]),
             Spacer(1, 4 * mm), Paragraph("Summary", st["Heading2"]),
             Paragraph(state.get("summary") or "(none)", st["Normal"]), Spacer(1, 4 * mm),
             Paragraph("Files", st["Heading2"])]
    rows = [["", "File", "Score", "Queue / outcome", "Note"]]
    thumbs = out_dir / "thumbs"
    thumbs.mkdir(exist_ok=True)
    for fid, f in state["files"].items():
        cell: Any = ""
        try:
            if f.get("validation", {}).get("ok"):
                tp = _thumb(Path(f["path"]), thumbs / ("%s_%s.png" % (case["case_id"], fid)))
                cell = RLImage(str(tp), width=18 * mm, height=18 * mm, kind="proportional")
        except Exception:  # a thumbnail is a nicety, never a reason to fail the report
            cell = ""
        score = "%.0f" % f["scores"][-1] if f["scores"] else "-"
        if len(f["scores"]) > 1:
            score += " (tries: %s)" % ", ".join("%.0f" % x for x in f["scores"])
        outcome = QUEUE_LABEL.get(f.get("queue"), f["disposition"].replace("_", " "))
        note = f.get("note") or "; ".join(f.get("validation", {}).get("problems", [])) or ""
        if f.get("validation", {}).get("duplicate_of"):
            note = "Duplicate of %s (same SHA-256)." % f["validation"]["duplicate_of"]
        rows.append([cell, Paragraph("%s<br/><font size=6>%s</font>" % (f["name"], (f.get("validation", {}).get("sha256") or "")[:16]),
                                     st["Normal"]), score, outcome, Paragraph(note, st["Normal"])])
    t = Table(rows, colWidths=[20 * mm, 42 * mm, 24 * mm, 32 * mm, 62 * mm], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("FONTSIZE", (0, 0), (-1, -1), 8)]))
    story += [t, Spacer(1, 4 * mm)]
    counts: Dict[str, int] = {}
    for f in state["files"].values():
        key = QUEUE_LABEL.get(f.get("queue"), f["disposition"].replace("_", " "))
        counts[key] = counts.get(key, 0) + 1
    story.append(Paragraph("Totals: " + ", ".join("%s %d" % (k, v) for k, v in sorted(counts.items())), st["Normal"]))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph("Limits. The quality score is a pixel-based proxy for NIST OpenLQM. It has not been "
                           "validated on real latent prints, and the 60 / 30 queue thresholds are working assumptions "
                           "to be confirmed by examiners.", st["Italic"]))
    doc.build(story)
    return path
