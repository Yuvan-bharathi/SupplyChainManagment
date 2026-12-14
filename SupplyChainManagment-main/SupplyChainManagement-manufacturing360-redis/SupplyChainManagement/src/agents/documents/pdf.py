"""One A4 PDF layout shared by every document type (reportlab platypus, no network, no fonts to install).

Rendering is deterministic (``rl_config.invariant``): the same spec always yields the same bytes, so the
stored SHA-256 proves an issued file is unchanged and regenerating unchanged facts is a no-op.
Client branding (logo, colours, wording) is a template change here, not a code change in each document.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from reportlab import rl_config  # type: ignore[import-untyped]
from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import ParagraphStyle  # type: ignore[import-untyped]
from reportlab.lib.units import mm  # type: ignore[import-untyped]
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # type: ignore[import-untyped]

INK = colors.HexColor("#1F2933")
MUTED = colors.HexColor("#52606D")
RULE = colors.HexColor("#CBD2D9")
BAND = colors.HexColor("#F0F4F8")

_BASE = ParagraphStyle("base", fontName="Helvetica", fontSize=8.5, leading=11, textColor=INK)
_SMALL = ParagraphStyle("small", parent=_BASE, fontSize=7.5, leading=9.5, textColor=MUTED)
_BOLD = ParagraphStyle("bold", parent=_BASE, fontName="Helvetica-Bold")
_RIGHT = ParagraphStyle("right", parent=_BASE, alignment=TA_RIGHT)
_CENTER = ParagraphStyle("center", parent=_BASE, alignment=TA_CENTER)
_HEAD = ParagraphStyle("head", parent=_BASE, fontName="Helvetica-Bold", textColor=colors.white)
_TITLE = ParagraphStyle("title", parent=_BASE, fontName="Helvetica-Bold", fontSize=16, leading=19, alignment=TA_RIGHT)
_COMPANY = ParagraphStyle("company", parent=_BASE, fontName="Helvetica-Bold", fontSize=13, leading=16, alignment=TA_LEFT)


@dataclass
class DocSpec:
    title: str                                   # e.g. "PURCHASE ORDER"
    number: str                                  # e.g. "PO-000001"
    company_name: str
    company_lines: list[str] = field(default_factory=list)
    meta: list[tuple[str, str]] = field(default_factory=list)          # label -> value, shown under the title
    parties: list[tuple[str, list[str]]] = field(default_factory=list)  # up to 2 boxes: heading, lines
    columns: list[str] = field(default_factory=list)
    col_widths: list[float] = field(default_factory=list)              # fractions of the usable width
    align: list[str] = field(default_factory=list)                     # 'L' / 'R' / 'C' per column
    rows: list[list[str]] = field(default_factory=list)
    totals: list[tuple[str, str]] = field(default_factory=list)        # last one is shown bold
    amount_words: str | None = None
    notes: list[str] = field(default_factory=list)
    signatory: str | None = None                                       # "For <company>"
    footer: str = ""
    accent: str = "#0B7A6E"


def _p(text: str, style: ParagraphStyle = _BASE) -> Paragraph:
    return Paragraph(escape(text or "").replace("\n", "<br/>"), style)


def render_pdf(spec: DocSpec) -> bytes:
    rl_config.invariant = 1  # deterministic bytes (no timestamps / random ids)
    accent = colors.HexColor(spec.accent)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
        title=f"{spec.title.title()} {spec.number}", author=spec.company_name, subject=spec.title.title(),
        creator="Document Preparation agent",
    )
    width = doc.width
    story: list = []

    # Header: company on the left, title + number + meta on the right
    left = [_p(spec.company_name, _COMPANY)] + [_p(line, _SMALL) for line in spec.company_lines]
    meta_rows = [[_p(k, _SMALL), _p(v, _RIGHT)] for k, v in spec.meta]
    right = [_p(spec.title, _TITLE), _p(spec.number, ParagraphStyle("num", parent=_RIGHT, fontName="Helvetica-Bold", fontSize=10))]
    if meta_rows:
        mt = Table(meta_rows, colWidths=[width * 0.18, width * 0.27])
        mt.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 1), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
        right += [Spacer(1, 4), mt]
    head = Table([[left, right]], colWidths=[width * 0.55, width * 0.45])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story += [head, Spacer(1, 4)]
    band = Table([[""]], colWidths=[width], rowHeights=[2.2])
    band.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), accent)]))
    story += [band, Spacer(1, 8)]

    # Party boxes
    if spec.parties:
        cells = []
        for heading, lines in spec.parties[:2]:
            cells.append([_p(heading.upper(), ParagraphStyle("ph", parent=_SMALL, fontName="Helvetica-Bold", textColor=accent))]
                         + [_p(line, _BOLD if i == 0 else _BASE) for i, line in enumerate(lines)])
        if len(cells) == 1:
            cells.append([""])
        pt = Table([cells], colWidths=[width / 2 - 3, width / 2 - 3], hAlign="LEFT")
        pt.setStyle(TableStyle([("BOX", (0, 0), (0, 0), 0.6, RULE), ("BOX", (1, 0), (1, 0), 0.6 if spec.parties[1:] else 0, RULE),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 7)]))
        story += [pt, Spacer(1, 10)]

    # Line items
    if spec.columns:
        styles = {"L": _BASE, "R": _RIGHT, "C": _CENTER}
        data = [[_p(c, _HEAD) for c in spec.columns]]
        for row in spec.rows:
            data.append([_p(v, styles.get(a, _BASE)) for v, a in zip(row, spec.align, strict=False)])
        lt = Table(data, colWidths=[width * f for f in spec.col_widths], repeatRows=1)
        ts = [("BACKGROUND", (0, 0), (-1, 0), accent), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE), ("TOPPADDING", (0, 0), (-1, -1), 4),
              ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        ts += [("BACKGROUND", (0, i), (-1, i), BAND) for i in range(2, len(data), 2)]
        lt.setStyle(TableStyle(ts))
        story += [lt, Spacer(1, 6)]

    # Totals + amount in words
    block: list = []
    if spec.totals:
        trows = []
        for i, (k, v) in enumerate(spec.totals):
            last = i == len(spec.totals) - 1
            trows.append([_p(k, _BOLD if last else _BASE), _p(v, ParagraphStyle("tv", parent=_RIGHT, fontName="Helvetica-Bold" if last else "Helvetica"))])
        tt = Table(trows, colWidths=[width * 0.24, width * 0.24], hAlign="RIGHT")
        tt.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), 0.8, INK), ("TOPPADDING", (0, 0), (-1, -1), 2),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        block.append(tt)
    if spec.amount_words:
        block += [Spacer(1, 4), _p(f"Amount in words: {spec.amount_words}", _BOLD)]
    if block:
        story.append(KeepTogether(block))

    # Notes / terms
    if spec.notes:
        story += [Spacer(1, 10), _p("TERMS AND NOTES", ParagraphStyle("nh", parent=_SMALL, fontName="Helvetica-Bold", textColor=accent))]
        story += [_p(f"{i}. {n}", _SMALL) for i, n in enumerate(spec.notes, 1)]

    # Signature
    if spec.signatory:
        sig = Table([[_p(spec.signatory, _BOLD)], [Spacer(1, 26)], [_p("Authorised Signatory", _SMALL)]],
                    colWidths=[width * 0.4], hAlign="RIGHT")
        sig.setStyle(TableStyle([("LINEABOVE", (0, 2), (0, 2), 0.6, INK), ("ALIGN", (0, 0), (-1, -1), "RIGHT")]))
        story += [Spacer(1, 16), KeepTogether([sig])]

    footer = spec.footer

    def _on_page(canvas, d):  # noqa: ANN001 - reportlab callback signature
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(d.leftMargin, 9 * mm, footer[:150])
        canvas.drawRightString(d.leftMargin + d.width, 9 * mm, f"Page {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buf.getvalue()
