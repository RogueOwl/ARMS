"""SF 701 (Activity Security Checklist, 11-2010), drawn from scratch.

The official PDF is an encrypted Word export with form fields. ARMS draws the
page itself, with lines and text positions read from that PDF's content
stream and the filled-in boxes placed where its form fields are, so it prints
on any printer without filling in a PDF form. If a new edition comes out, the
constants here need updating to match.

Filled in: division/branch/office, room number, month and year, and the
eight items in the left column. The daily initials and times are written in.

Coordinates are PDF-native: points from the bottom left of a landscape page.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from arms.pdf import PDF, text_width, wrap

TITLE = "SF 701"
PAGE_WIDTH, PAGE_HEIGHT = 792, 612  # US Letter, landscape
ITEM_COUNT = 8

_LEFT, _RIGHT = 30.6, 769.8
# Lines across the page, top to bottom: (y, thickness).
_TOP = 560.4
_HEADER_BOTTOM = 534.0
_STATEMENT_BOTTOM = 499.92
_TO_BOTTOM = 469.32
_DAYS_BOTTOM = 455.4
_ROW_HEIGHT = 31.44
# Bottoms of the 8 item rows, then of the initials and time rows.
_ROW_BOTTOMS = (423.84, 392.4, 360.96, 329.52, 298.08, 266.64, 235.2, 203.76, 172.32)
_TABLE_BOTTOM = 139.08
_ITEM_RIGHT = 169.92  # the thick line right of the items
# Each day's left line; the 31st's right one is the page's.
_DAY_LINES = (
    190.08, 209.4, 228.72, 247.92, 267.24, 286.56, 305.88, 325.2, 344.52, 363.84,
    383.16, 402.36, 421.68, 441.0, 460.32, 479.64, 498.96, 518.28, 537.6, 556.92, 576.12,
    595.44, 614.76, 634.08, 653.4, 672.72, 692.04, 711.36, 730.56, 749.88,
)  # fmt: skip
_DAY_X = (  # where each day's number starts
    178.68, 198.0, 217.32, 236.53, 255.85, 275.17, 294.49, 313.81, 333.13, 350.41, 369.73,
    389.05, 408.25, 427.57, 446.89, 466.21, 485.53, 504.85, 524.17, 543.5, 562.82, 582.01,
    601.33, 620.65, 639.98, 659.3, 678.62, 697.94, 717.26, 736.46, 755.78,
)  # fmt: skip

# Fields: (left, bottom, right, top), as on the official form.
_DIVISION = (289.68, 534.48, 539.28, 549.47)
_ROOM = (540.96, 534.48, 651.84, 549.47)
_MONTH = (653.52, 534.48, 769.2, 549.47)
_SIZE = 10.0  # filled-in text

# Items: text from here to the thick line, starting on the line of its number.
_ITEM_X = 45.0
_ITEM_WIDTH = _ITEM_RIGHT - 1.5 - _ITEM_X
_ITEM_SIZE = 8.04
_MIN_ITEM_SIZE = 4.0
_LEADING = 1.15  # line spacing, in ems


@dataclass
class Checklist:
    division: str = ""
    room: str = ""
    month: str = ""  # "December 2026"
    items: list[str] = field(default_factory=list)  # up to ITEM_COUNT, "" to write in


def _item_layout(text: str) -> tuple[float, list[str]] | None:
    """(font size, lines) for an item to fill its box, as large as fits up
    to the form's own size; None if it won't fit even at the smallest."""
    room = _ROW_HEIGHT - 4
    size = _ITEM_SIZE
    while size >= _MIN_ITEM_SIZE:
        lines = wrap(text, size, _ITEM_WIDTH, family="serif")
        if size + (len(lines) - 1) * size * _LEADING <= room:
            return size, lines
        size -= 0.25
    return None


def item_fits(text: str) -> bool:
    return _item_layout(text.strip()) is not None


def _rule(pdf: PDF, x1: float, y1: float, x2: float, y2: float, width: float) -> None:
    """A line drawn as the official form's filled rectangles are: y1/x1 is the
    bottom/left edge, and it grows up/right by its width."""
    if y1 == y2:
        pdf.line(x1, y1 + width / 2, x2, y2 + width / 2, width)
    else:
        pdf.line(x1 + width / 2, y1, x2 + width / 2, y2, width)


def _field(pdf: PDF, box: tuple[float, float, float, float], text: str) -> None:
    """One line, made smaller if it wouldn't fit. Nothing is cut off."""
    if not text:
        return
    left, bottom, right, top = box
    width = right - left - 4
    size = _SIZE
    actual = text_width(text, size, family="serif")
    if actual > width:
        size *= width / actual
    pdf.text(left + 2, bottom + 3.5, text, size, family="serif")


def _draw_form(pdf: PDF) -> None:
    serif = {"family": "serif"}
    # Rules across, with the heavy top and bottom ones.
    _rule(pdf, _LEFT, _TOP, 769.56, _TOP, 2.16)
    for y in (_HEADER_BOTTOM, _STATEMENT_BOTTOM, _TO_BOTTOM, _DAYS_BOTTOM, *_ROW_BOTTOMS):
        _rule(pdf, _LEFT, y, _RIGHT if y <= _TO_BOTTOM else 769.56, y, 0.48)
    _rule(pdf, 29.88, _TABLE_BOTTOM, 769.32, _TABLE_BOTTOM, 2.16)

    # Header boxes.
    _rule(pdf, 286.92, 500.4, 286.92, _TOP, 2.16)
    for x in (539.76, 652.32):
        _rule(pdf, x, 534.48, x, _TOP, 0.48)
    for x in (224.76, 476.76):
        _rule(pdf, x, _TO_BOTTOM + 0.48, x, _STATEMENT_BOTTOM, 0.48)
    # The table's columns.
    _rule(pdf, _ITEM_RIGHT, 141.24, _ITEM_RIGHT, _TO_BOTTOM, 2.16)
    for x in _DAY_LINES:
        _rule(pdf, x, 141.24, x, _TO_BOTTOM, 0.48)
    _rule(pdf, 769.32, _TABLE_BOTTOM, 769.32, _TO_BOTTOM, 0.48)

    pdf.text(59.52, 543.24, "ACTIVITY SECURITY CHECKLIST", 12, bold=True, **serif)
    pdf.text(293.4, 551.04, "DIVISION/BRANCH/OFFICE", 8.04, **serif)
    pdf.text(545.41, 551.04, "ROOM NUMBER", 8.04, **serif)
    pdf.text(657.85, 551.04, "MONTH AND YEAR", 8.04, **serif)
    pdf.text(36, 523.92, "Irregularities discovered will be promptly reported to the designated", 9, **serif)
    pdf.text(36, 513.48, "Security Office for corrective action.", 9, **serif)
    pdf.text(512.64, 524.76, "Statement", 8.04, **serif)
    _rule(pdf, 512.64, 523.56, 544.68, 523.56, 0.36)
    pdf.text(
        376.56, 502.44,
        "I have conducted a security inspection of this work area and checked all the items listed below.",
        8.04, **serif,
    )  # fmt: skip
    for x, label, italic_x in ((36, "TO", 51.96), (230.4, "FROM", 261.24), (482.4, "THROUGH", 533.76)):
        pdf.text(x, 488.88, label, 9.96, **serif)
        pdf.text(italic_x, 488.88, "(if required)", 9.96, italic=True, **serif)

    pdf.text(86.04, 458.28, "*ITEM", 9.96, **serif)
    for day, x in enumerate(_DAY_X, start=1):
        pdf.text(x, 460.08, str(day), 8.04, **serif)
    for number in range(1, ITEM_COUNT + 1):
        pdf.text(36, 446.04 - (number - 1) * _ROW_HEIGHT, f"{number}.", 8.04, **serif)
    pdf.text(47.52, 194.52, "INITIAL FOR DAILY REPORT", 8.04, **serif)
    pdf.text(90.96, 163.08, "TIME", 8.04, **serif)

    pdf.text(
        36, 110.76,
        "* Fill in each ITEM as needed in order to meet your organization\u2019s requirements; e.g. "
        "\u201c1. Security alarm(s) and related equipment have been activated (where appropriate).\u201d",
        9.96, **serif,
    )  # fmt: skip
    # The official form's footer is in Calibri, narrower than Helvetica.
    calibri = {"scale": 88}
    pdf.text(36, 53.28, "701-101", 9, **calibri)
    pdf.text(36, 42.24, "NSN 7540-01-213-7899", 9, **calibri)
    pdf.text(612, 53.28, "STANDARD FORM 701 (11-2010)", 9, bold=True, **calibri)
    pdf.text(612, 42.24, "Prescribed by NARA/ISOO", 9, **calibri)
    pdf.text(612, 31.32, "32 CFR PART 2001", 9, **calibri)
    pdf.text(686.6, 31.32, "EO 13526", 9, **calibri)


def build_pdf(checklist: Checklist) -> bytes:
    """One page. Raises ValueError if an item is too long for its box."""
    pdf = PDF(TITLE, PAGE_WIDTH, PAGE_HEIGHT)
    pdf.add_page()
    _draw_form(pdf)
    _field(pdf, _DIVISION, checklist.division)
    _field(pdf, _ROOM, checklist.room)
    _field(pdf, _MONTH, checklist.month)
    for number, text in enumerate(checklist.items[:ITEM_COUNT], start=1):
        text = text.strip()
        if not text:
            continue
        layout = _item_layout(text)
        if layout is None:
            raise ValueError(f"Item {number} is too long to fit on the form.")
        size, lines = layout
        baseline = 446.04 - (number - 1) * _ROW_HEIGHT
        for i, line in enumerate(lines):
            pdf.text(_ITEM_X, baseline - i * size * _LEADING, line, size, family="serif")
    return pdf.to_bytes()
