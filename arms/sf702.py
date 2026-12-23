"""SF 702 (Security Container Check Sheet, REV. 1/2020), drawn from scratch.

The official PDF is a static XFA form. ARMS draws its page itself, with lines
and text positions read from that page's content stream, so it prints on any
printer without filling in a PDF form. If a new edition comes out, the
constants here need updating to match.

The page has two columns of 22 rows, the left one headed TO and THRU, the
right one FROM, room number, building and container number. Filled in: room
number, building, container number, and the month and year in both
MONTH/DAY/YEAR boxes. By request, the DATE column is never filled in, as a
container can be opened and checked more than once a day.

Coordinates are PDF-native: points from the bottom left of a portrait page,
for the left column; the right one is drawn the same, moved by _RIGHT_COLUMN.
"""

from __future__ import annotations

from dataclasses import dataclass

from arms.pdf import PDF, text_width

TITLE = "SF 702"

_RIGHT_COLUMN = (288.275, -0.437)  # (dx, dy) of the right column's contents
_FRAMES = (27.816, 316.278)  # each column's left frame line
_FRAME_WIDTH = 269.015
_FRAME_TOP, _FRAME_BOTTOM = 757.557, 62.512
_HEAVY, _THIN = 2.0, 0.72

_LEFT, _RIGHT = 29.234, 296.238  # of the rules across a column
_RULES = (727.328, 696.464, 684.862, 642.889, 621.023)
# Tops of the 22 rows; the last ends on the frame.
_ROW_TOPS = (
    592.277, 568.253, 544.232, 520.209, 496.165, 472.147, 448.121, 424.097, 400.073, 376.053,
    352.023, 328.005, 303.982, 279.936, 255.918, 231.891, 207.868, 183.847, 159.823, 135.799,
    111.779, 87.735,
)  # fmt: skip
ROWS_PER_SHEET = 2 * len(_ROW_TOPS)
_GUARD = (235.602, 295.229)  # the guard check's two lines per row
# Lines between columns: those up to the OPENED BY etc. headings, and those
# up to INITIALS/TIME.
_GROUP_LINES = (52.115, 113.287, 174.334, 235.075)
_TIME_LINES = (88.966, 150.013, 210.753, 271.871)
_TABLE_TOP, _SUBHEAD_TOP = 620.331, 602.056
_TABLE_BOTTOM = 63.082

_SIZE = 9.0  # filled-in text
# Fields: (x, baseline, width).
_MONTH = (31.391, 624.6, 262.0)  # in each column
_ROOM = (379.367, 699.6, 73.0)
_BUILDING = (457.41, 699.6, 60.0)
_CONTAINER = (522.629, 699.6, 58.5)

_CERTIFICATION = (
    "I CERTIFY, BY MY INITIALS BELOW, THAT I HAVE OPENED,",
    "CLOSED OR CHECKED THIS SECURITY CONTAINER IN",
    "ACCORDANCE WITH PERTINENT AGENCY REGULATIONS AND",
    "OPERATING INSTRUCTIONS.",
)


@dataclass
class CheckSheet:
    room: str = ""
    building: str = ""
    container: str = ""
    month: str = ""  # "December 2026", in both MONTH/DAY/YEAR boxes


def _field(pdf: PDF, box: tuple[float, float, float], text: str) -> None:
    """One line, made smaller if it wouldn't fit. Nothing is cut off."""
    if not text:
        return
    x, baseline, width = box
    size = _SIZE
    actual = text_width(text, size)
    if actual > width:
        size *= width / actual
    pdf.text(x, baseline, text, size)


class _Column:
    """Draws one column's table, moved by (dx, dy)."""

    def __init__(self, pdf: PDF, dx: float, dy: float) -> None:
        self.pdf, self.dx, self.dy = pdf, dx, dy

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = _THIN) -> None:
        self.pdf.line(x1 + self.dx, y1 + self.dy, x2 + self.dx, y2 + self.dy, width)

    def text(self, x: float, y: float, text: str, size: float, **style) -> None:
        self.pdf.text(x + self.dx, y + self.dy, text, size, **style)

    def draw(self) -> None:
        for y in _RULES:
            self.line(_LEFT, y, _RIGHT, y)
        for top in _ROW_TOPS:
            self.line(_LEFT, top, _RIGHT, top)
        for top, bottom in zip(_ROW_TOPS, (*_ROW_TOPS[1:], _FRAME_BOTTOM)):
            middle = (top + bottom) / 2 if bottom != _FRAME_BOTTOM else 74.616
            self.line(_GUARD[0], middle, _GUARD[1], middle)
        self.line(52.866, 602.714, 295.115, 602.714)
        for x in _GROUP_LINES:
            self.line(x, _TABLE_BOTTOM, x, _TABLE_TOP)
        for x in _TIME_LINES:
            self.line(x, _TABLE_BOTTOM, x, _SUBHEAD_TOP)

        self.text(31.391, 635.092, "MONTH/DAY/YEAR", 7)
        for i, (x, letter) in enumerate(zip((37.53, 37.726, 37.922, 37.726), "DATE")):
            self.text(x, 614.078 - 7 * i, letter, 7)
        for x, label in ((62.401, "OPENED BY"), (123.322, "CLOSED BY"), (181.527, "CHECKED BY")):
            self.text(x, 609.829, label, 7)
        self.text(239.55, 614.029, "GUARD CHECK", 7)
        self.text(247.516, 605.608, "(if required)", 7, italic=True)
        for x in (56.325, 116.854, 178.083, 239.067):
            self.text(x, 595.367, "INITIALS", 7)
        for x in (92.613, 153.66, 214.441, 274.788):
            self.text(x, 595.367, "TIME", 7)


def _draw_form(pdf: PDF) -> None:
    for left in _FRAMES:
        right = left + _FRAME_WIDTH
        # Heavy frame, the horizontal lines reaching over the corners.
        pdf.line(left - 1, _FRAME_TOP, right + 1, _FRAME_TOP, _HEAVY)
        pdf.line(left - 1, _FRAME_BOTTOM, right + 1, _FRAME_BOTTOM, _HEAVY)
        pdf.line(left, _FRAME_BOTTOM - 1, left, _FRAME_TOP + 1, _HEAVY)
        pdf.line(right, _FRAME_BOTTOM - 1, right, _FRAME_TOP + 1, _HEAVY)
    _Column(pdf, 0, 0).draw()
    _Column(pdf, *_RIGHT_COLUMN).draw()
    # Not quite the same distance apart as the rest.
    for title, heading, text in ((50.151, 131.603, 41.235), (337.881, 419.336, 330.192)):
        pdf.text(title, 739.385, "SECURITY CONTAINER CHECK SHEET", 12, bold=True)
        pdf.text(heading, 687.962, "CERTIFICATION", 8, bold=True)
        for i, line in enumerate(_CERTIFICATION):
            # The first line starts with a space.
            x = text + (text_width(" ", 8, bold=True, italic=True) if i == 0 else 0)
            pdf.text(x, 675.106 - 9.6 * i, line, 8, bold=True, italic=True)

    # The left column's header.
    pdf.line(165.75, 696.541, 165.75, 726.551, _THIN)
    pdf.text(31.391, 717.46, "TO", 9, bold=True)
    pdf.text(45.834, 717.46, "(if required)", 8, italic=True)
    pdf.text(169.413, 717.17, "THRU", 9, bold=True)
    pdf.text(197.187, 717.17, "(if required)", 8, italic=True)
    # The right column's.
    for x in (375.866, 454.658, 519.786):
        pdf.line(x, 696.541, x, 726.551, _THIN)
    pdf.text(319.391, 717.46, "FROM", 9, bold=True)
    pdf.text(379.367, 718.042, "ROOM NUMBER", 7)
    pdf.text(457.41, 718.042, "BUILDING", 7)
    pdf.text(522.629, 720.443, "CONTAINER", 7)
    pdf.text(522.629, 712.043, "NUMBER", 7)

    pdf.text(412.361, 52.017, "STANDARD FORM 702 (REV. 1/2020)", 10, bold=True)
    pdf.text(489.97, 42.838, "Prescribed by NARA/ISOO", 8)
    pdf.text(476.162, 33.622, "32 CFR PART 2001 EO 13526", 8)


def build_pdf(sheets: list[CheckSheet]) -> bytes:
    """One page per sheet."""
    pdf = PDF(TITLE)
    for sheet in sheets:
        pdf.add_page()
        _draw_form(pdf)
        _field(pdf, _ROOM, sheet.room)
        _field(pdf, _BUILDING, sheet.building)
        _field(pdf, _CONTAINER, sheet.container)
        x, baseline, width = _MONTH
        _field(pdf, _MONTH, sheet.month)
        _field(pdf, (x + _RIGHT_COLUMN[0], baseline + _RIGHT_COLUMN[1], width), sheet.month)
    return pdf.to_bytes()
