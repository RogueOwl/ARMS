"""DA Form 2062 (Hand Receipt/Shortage Listing, DEC 2023), drawn from scratch.

The Army's PDF of this form is XFA-only: it contains no page that anything but
Adobe Reader can show, print or fill. So this draws the form itself, using the
positions and line weights from that PDF's own template, and fills it in.
If a new edition comes out, the constants here need updating to match.

Positions are in millimetres from the top left of the frame, as in the template.
"""

from __future__ import annotations

from dataclasses import dataclass

from arms import db
from arms.mal_report import natural_key
from arms.pdf import PAGE_HEIGHT, PAGE_WIDTH, PDF, text_width, wrap
from arms.screens.personnel import format_personnel_display

TITLE = "DA Form 2062"
INVENTORY_FROM = "Arms Room"

_MM = 72 / 25.4
_THIN, _MEDIUM, _FRAME = 0.1764 * _MM, 0.3528 * _MM, 0.441 * _MM
_LEFT = 9.525  # frame's left edge on the page
_WIDTH = 261.055

# Row boundaries: 19 item rows on the first page, 22 on continuation pages.
_FIRST_ROWS = (
    29.842, 38.52, 46.775, 55.03, 63.285, 71.54, 79.795, 88.05, 96.305, 104.56, 112.815,
    121.07, 129.537, 137.792, 146.047, 154.302, 162.555, 170.669, 178.783, 186.897,
)  # fmt: skip
_NEXT_ROWS = (
    21.166, 29.844, 38.099, 46.354, 54.609, 62.864, 71.119, 79.374, 87.629, 95.884, 104.139,
    112.394, 120.861, 129.116, 137.371, 145.626, 153.879, 161.993, 170.107, 178.221,
    186.335, 194.449, 202.494,
)  # fmt: skip
# Column boundaries: item no., material no., description, ARC, CIIC, UI, qty auth, A-F.
_COLUMNS = (
    0, 9.295, 63.252, 170.815, 181.215, 191.625, 200.092,
    209.058, 217.724, 226.39, 235.056, 243.722, 252.388, _WIDTH,
)  # fmt: skip
_QUANTITY = 7  # index of quantity column A
# Title lines and letter of each column before the quantities.
_HEADINGS = (
    (("ITEM", "NO."), "a."), (("MATERIAL NUMBER",), "b."), (("ITEM DESCRIPTION",), "c."),
    (("ARC",), "d."), (("CIIC",), "e."), (("UI",), "f."), (("QTY", "AUTH"), "g."),
)  # fmt: skip
_FORM_TITLE = "HAND RECEIPT/SHORTAGE LISTING"
_FORM_TITLE_WIDTH = 17.668  # in bold, per point of font size (pdf.py only knows regular)

_SIZE = 9.0  # filled-in text
_LEADING = 10.0
_LINES_PER_ROW = 2


@dataclass
class Item:
    description: str
    material_number: str = ""
    quantity: int = 1
    unit: str = "EA"


@dataclass
class Receipt:
    items: list[Item]
    issued_to: str = ""  # blank is left to write in


def hand_receipts(conn, weapon_ids: set[int], fill_to: bool = True) -> list[Receipt]:
    """One receipt per weapon, in stock number order, made out to whoever the
    weapon is assigned to on the MAL (unless fill_to is off). Its items are the weapon, then any optic
    assigned to it, then the included additional items."""
    numbers = db.get_material_numbers(conn)
    extras = [
        Item(row["description"], row["material_number"], row["quantity"], row["unit"])
        for row in db.list_receipt_items(conn)
        if row["included"]
    ]
    weapons = [w for w in db.list_weapons_with_mal(conn) if w["id"] in weapon_ids]
    weapons.sort(key=lambda w: (natural_key(w["stock_number"]), natural_key(w["serial_number"])))

    def serialized(name: str, serial: str, stock_number: str = "") -> Item:
        description = f"{name}, SN: {serial}"
        if stock_number:  # blank on weapons from very old databases
            description += f", Stock #: {stock_number}"
        return Item(description, numbers.get(db.item_type_key(name), ""))

    def assigned_to(weapon) -> str:
        if not fill_to or not weapon["assigned_personnel_id"]:
            return ""
        return format_personnel_display(
            weapon["personnel_name"], weapon["personnel_rank"] or "", weapon["personnel_section"] or ""
        )

    return [
        Receipt(
            [
                serialized(weapon["nomenclature"], weapon["serial_number"], weapon["stock_number"]),
                *(serialized(o["optic_type"], o["serial_number"]) for o in db.get_optics_for_item(conn, weapon["id"])),
                *extras,
            ],
            assigned_to(weapon),
        )
        for weapon in weapons
    ]


def inventories(conn) -> list[Receipt]:
    """The opening and closing inventory. UI is left blank, to write in."""
    items = [
        Item(row["description"], row["stock_number"], row["quantity"], unit="")
        for row in db.list_inventory_items(conn)
    ]
    return [Receipt(items, "Opening"), Receipt(items, "Closing")]


class _Page:
    """Drawing in millimetres from the frame's top left, y downwards."""

    def __init__(self, pdf: PDF, top: float) -> None:
        pdf.add_page()
        self.pdf = pdf
        self.top = top

    def _xy(self, x: float, y: float) -> tuple[float, float]:
        return (_LEFT + x) * _MM, self.pdf.height - (self.top + y) * _MM

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = _THIN) -> None:
        self.pdf.line(*self._xy(x1, y1), *self._xy(x2, y2), width)

    def text(self, x: float, y: float, text: str, size: float = 8, **style) -> None:
        """y is the baseline."""
        self.pdf.text(*self._xy(x, y), text, size, **style)

    def centered(self, x: float, y: float, text: str, size: float = 8, **style) -> None:
        self.text(x - text_width(text, size) / _MM / 2, y, text, size, **style)

    def right(self, x: float, y: float, text: str, size: float = 8, **style) -> None:
        self.text(x - text_width(text, size) / _MM, y, text, size, **style)


def _draw_table(page: _Page, top: float, rows: tuple[float, ...]) -> None:
    """The item table's grid and column headings; `top` is its top edge."""
    sub = top + 6.139  # line between "h. QUANTITY" and A-F
    for y in (top, *rows[:-1]):
        page.line(0, y, _WIDTH, y)
    page.line(_COLUMNS[_QUANTITY], sub, _WIDTH, sub)
    for index, x in enumerate(_COLUMNS[1:-1], start=1):
        page.line(x, sub if index > _QUANTITY else top, x, rows[-1])
    for index, (title, letter) in enumerate(_HEADINGS):
        center = (_COLUMNS[index] + _COLUMNS[index + 1]) / 2
        for number, line in enumerate(title):
            page.centered(center, top + 3.6 + 2.82 * number, line)
        page.centered(center, top + 9.25, letter, italic=True)
    page.text(_COLUMNS[_QUANTITY] + 1.16, top + 4.2, "h.", italic=True)
    page.text(_COLUMNS[_QUANTITY] + 4.6, top + 4.2, "QUANTITY")
    for index, letter in enumerate("ABCDEF", start=_QUANTITY):
        page.centered((_COLUMNS[index] + _COLUMNS[index + 1]) / 2, sub + 3.45, letter)


def _draw_frame(page: _Page, top: float, bottom: float) -> None:
    half = _FRAME / _MM / 2
    page.line(-half, top, _WIDTH + half, top, _FRAME)
    page.line(-half, bottom, _WIDTH + half, bottom, _FRAME)
    page.line(0, top, 0, bottom, _FRAME)
    page.line(_WIDTH, top, _WIDTH, bottom, _FRAME)


def _fitted(page: _Page, x: float, y: float, text: str, width: float) -> None:
    """Text in a one-line field, made smaller if it wouldn't fit."""
    size = 10.0
    actual = text_width(text, size) / _MM
    page.text(x, y, text, size * min(1.0, width / actual) if actual else size)


def _first_page(pdf: PDF, issued_from: str, issued_to: str, number: str) -> _Page:
    page = _Page(pdf, 6.35)
    _draw_frame(page, 0, 197.556)
    center = 33.08
    page.text(center - _FORM_TITLE_WIDTH * 9 / _MM / 2, 3.7, _FORM_TITLE, 9, bold=True)
    page.centered(center, 6.85, "For use of this form, see AR 710-4.", italic=True)
    page.centered(center, 10.0, "The proponent agency is DCS, G-4.", italic=True)
    for x in (66.086, 144.167, 222.248):
        page.line(x, 0, x, 10.792)
    page.text(67.23, 3.2, "FROM:")
    page.text(145.425, 3.2, "TO:")
    page.text(223.301, 3.2, "HAND RECEIPT IDENTIFIER", 7.8)
    _fitted(page, 67.9, 8.5, issued_from, 74.5)
    _fitted(page, 146.0, 8.5, issued_to, 74.5)

    page.line(0, 10.792, _WIDTH, 10.792, _MEDIUM)
    for x in (29.783, 89.541, 149.299, 209.058, 239.408):
        page.line(x, 10.792, x, 19.26)
    page.centered(14.7, 14.4, "Complete this Row for", 7)
    page.centered(14.7, 17.3, "Shortage Listing or CHR", 7)
    for x, label in (
        (31.083, "END ITEM MATERIAL NUMBER"), (90.645, "END ITEM DESCRIPTION"),
        (150.625, "PUBLICATION NUMBER"), (210.098, "PUBLICATION DATE"), (240.594, "QUANTITY"),
    ):  # fmt: skip
        page.text(x, 13.8, label)

    _draw_table(page, 19.26, _FIRST_ROWS)
    page.line(0, _FIRST_ROWS[-1], _WIDTH, _FIRST_ROWS[-1], _MEDIUM)
    page.text(
        1.198, 193.6,
        "THIS FORM IS ONLY USED WITH HANDWRITTEN SIGNATURES FOR MULTIPLE INVENTORIES "
        "BY AN INDIVIDUAL OR BY MULTIPLE PERSONS.",
    )  # fmt: skip
    page.text(0, 201.6, "DA FORM 2062, DEC 2023", 10, bold=True)
    page.centered(130.2, 201.0, "PREVIOUS EDITIONS ARE OBSOLETE.")
    page.text(219.781, 200.4, "APD AEM v1.01", 6)
    page.right(_WIDTH, 201.0, number)
    return page


def _next_page(pdf: PDF, number: str) -> _Page:
    page = _Page(pdf, 3.175)
    _draw_frame(page, 6.35, 202.494)
    continued = "(continued)"
    width = _FORM_TITLE_WIDTH * 8 / _MM + 1
    x = 130.175 - (width + text_width(continued, 8) / _MM) / 2
    page.text(x, 9.6, _FORM_TITLE, 8, bold=True)
    page.text(x + width, 9.6, continued, 8, italic=True)
    _draw_table(page, 10.584, _NEXT_ROWS)
    page.text(0, 205.9, "DA FORM 2062, DEC 2023", 8, bold=True, italic=True)
    page.text(219.781, 205.3, "APD AEM v1.01", 6)
    page.right(_WIDTH, 205.9, number)
    return page


def _rows(items: list[Item]) -> list[tuple[dict[int, str], list[str], list[str]]]:
    """(one-line cells by column, material number lines, description lines) per
    table row. An
    item too long for its row goes on in the next one - nothing is cut off."""
    rows = []
    for number, item in enumerate(items, start=1):
        material = wrap(item.material_number, _SIZE, (_COLUMNS[2] - _COLUMNS[1] - 3) * _MM)
        description = wrap(item.description, _SIZE, (_COLUMNS[3] - _COLUMNS[2] - 3) * _MM)
        for start in range(0, max(len(material), len(description)), _LINES_PER_ROW):
            end = start + _LINES_PER_ROW
            cells = {0: str(number), 5: item.unit, 6: str(item.quantity)} if start == 0 else {}
            rows.append((cells, material[start:end], description[start:end]))
    return rows


def _chunks(receipt: Receipt) -> list[list]:
    """The table rows on each of its pages."""
    rows = _rows(receipt.items)
    first, following = len(_FIRST_ROWS) - 1, len(_NEXT_ROWS) - 1
    return [rows[:first]] + [rows[i : i + following] for i in range(first, len(rows), following)]


def page_count(receipt: Receipt) -> int:
    return len(_chunks(receipt))


def build_pdf(receipts: list[Receipt], issued_from: str, separate_sheets: bool = False) -> bytes:
    """All the receipts in one PDF, each starting on a page of its own and
    numbered by itself. ARC, CIIC and columns A-F are left to write in.
    separate_sheets is for printing on both sides: a blank page follows a
    receipt with an odd number of pages, so the next one starts a new sheet."""
    pdf = PDF(TITLE, PAGE_HEIGHT, PAGE_WIDTH)  # landscape
    for position, receipt in enumerate(receipts, start=1):
        chunks = _chunks(receipt)
        for index, chunk in enumerate(chunks):
            number = f"Page {index + 1} of {len(chunks)}"
            if index == 0:
                page = _first_page(pdf, issued_from, receipt.issued_to, number)
                edges = _FIRST_ROWS
            else:
                page = _next_page(pdf, number)
                edges = _NEXT_ROWS
            for top, bottom, (cells, material, description) in zip(edges, edges[1:], chunk):
                middle = (top + bottom) / 2 + 0.35 * _SIZE / _MM  # baseline of a centred line
                for column, lines in ((1, material), (2, description)):
                    for i, line in enumerate(lines):
                        offset = (i - (len(lines) - 1) / 2) * _LEADING / _MM
                        page.text(_COLUMNS[column] + 1.5, middle + offset, line, _SIZE)
                for column, value in cells.items():
                    center = (_COLUMNS[column] + _COLUMNS[column + 1]) / 2
                    page.centered(center, middle, value, _SIZE)
        if separate_sheets and len(chunks) % 2 and position < len(receipts):
            pdf.add_page()
    return pdf.to_bytes()
