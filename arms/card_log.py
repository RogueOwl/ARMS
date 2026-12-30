"""The weapons card log: a blank page to write in who signed for which card."""

from __future__ import annotations

from arms.pdf import PAGE_HEIGHT, PAGE_WIDTH, PDF, text_width

TITLE = "Weapons Card Log"

WIDTH, HEIGHT = PAGE_HEIGHT, PAGE_WIDTH  # landscape
_MARGIN = 36
_ROWS = 18
_ROW_HEIGHT = 26  # room to write by hand
_HEADER_HEIGHT = 30
_SIZE = 9.5
_COLUMNS = (
    (("Stock #",), 70),
    (("Serial",), 110),
    (("Optic Serial",), 110),
    (("Name",), 145),
    (("Signature",), 145),
    (("Date Signed",), 70),
    (("Turn-In", "(Armorer Initials)"), 70),
)


def build_pdf() -> bytes:
    pdf = PDF(TITLE, WIDTH, HEIGHT)
    pdf.add_page()
    right = WIDTH - _MARGIN
    y = HEIGHT - _MARGIN - 14
    pdf.text(_MARGIN, y, TITLE, 15, bold=True)
    page = "Page ______ of ______"
    pdf.text(right - text_width(page, _SIZE), y, page, _SIZE)

    top = y - 12
    bottom = top - _HEADER_HEIGHT - _ROWS * _ROW_HEIGHT
    pdf.shaded_box(_MARGIN, top - _HEADER_HEIGHT, right - _MARGIN, _HEADER_HEIGHT)
    x = _MARGIN
    for lines, width in _COLUMNS:
        pdf.line(x, top, x, bottom)
        baseline = top - _HEADER_HEIGHT / 2 - 3.5 + 5.5 * (len(lines) - 1)
        for i, line in enumerate(lines):
            size = min(_SIZE, _SIZE * (width - 6) / text_width(line, _SIZE, bold=True))
            left = x + (width - text_width(line, size, bold=True)) / 2
            pdf.text(left, baseline - 11 * i, line, size, bold=True)
        x += width
    pdf.line(right, top, right, bottom)
    pdf.line(_MARGIN, top, right, top)
    for row in range(_ROWS + 1):
        y = top - _HEADER_HEIGHT - row * _ROW_HEIGHT
        pdf.line(_MARGIN, y, right, y)
    return pdf.to_bytes()
