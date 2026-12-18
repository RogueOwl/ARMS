"""DA Form 3749 (Equipment Receipt, DEC 2023): weapons cards, drawn from scratch.

The Army's PDF holds four cards on a letter page, each a front with a reverse
beside it, to cut out and fold. ARMS draws that page itself, with positions
and line weights taken from that PDF, so that it prints on any printer
without filling in a PDF form. If a new edition comes out, the constants here
need updating to match.

Double-sided printing instead puts eight fronts on the front of the sheet and
their reverses on the back, behind them: printed flipping on the long edge,
what is at x on the front is at PAGE_WIDTH - x on the back.

Positions are in points from the top left of a card's frame, y downwards.
"""

from __future__ import annotations

from dataclasses import dataclass

from arms import db
from arms.mal_report import natural_key
from arms.pdf import PAGE_WIDTH, PDF, text_width

TITLE = "DA Form 3749"
ISSUED_FROM = "Arms Room"  # box 6

_FRAME_WIDTH, _FRAME_HEIGHT = 244.675, 158.958
_FRAME, _MEDIUM, _THIN = 1.5, 1.0, 0.5
# Tops of the four card frames from the top of the page, as on the official
# page (the spacing isn't quite even there either).
_CARD_TOPS = (24.599, 211.799, 399.626, 585.598)
# Single-sided: the front's frame and the reverse's left edge.
_FRONT_X, _REVERSE_X = 80.802, 331.75
# Double-sided: the two columns' frames, centred on the page.
_GAP = 18.0
_COLUMNS = (
    (PAGE_WIDTH - 2 * _FRAME_WIDTH - _GAP) / 2,
    (PAGE_WIDTH + _GAP) / 2,
)
PER_PAGE_SINGLE = len(_CARD_TOPS)
PER_SHEET_DOUBLE = len(_CARD_TOPS) * len(_COLUMNS)

_SIZE = 9.0  # filled-in text
_FIELD_HEIGHT = 10.0
# Box: (x, top, width) of the field the official form fills in.
_UNIT = (2.321, 24.401, 172.0)
_RECEIPT_NO = (178.795, 24.401, 63.0)
_MATERIAL_NO = (2.321, 48.739, 135.0)
_SERIAL_NO = (141.595, 48.739, 100.0)
_DESCRIPTION = (2.321, 72.138, 240.0)
_FROM = (2.321, 96.502, 145.0)  # ends on the line drawn for it
_NAME = (2.321, 120.138, 238.74)


@dataclass
class Card:
    unit: str  # box 1
    receipt_number: str  # box 2: the weapon's stock number
    material_number: str  # box 3: the NSN
    serial_number: str
    description: str
    name: str = ""  # box 7, blank to write in


def weapon_cards(conn, weapon_ids: set[int], unit: str) -> list[Card]:
    """One card per weapon, in stock number order. The name is whoever the
    weapon is assigned to on the MAL, or blank if no one is."""
    numbers = db.get_material_numbers(conn)
    weapons = [w for w in db.list_weapons_with_mal(conn) if w["id"] in weapon_ids]
    weapons.sort(key=lambda w: (natural_key(w["stock_number"]), natural_key(w["serial_number"])))
    return [
        Card(
            unit,
            w["stock_number"],
            numbers.get(db.item_type_key(w["nomenclature"]), ""),
            w["serial_number"],
            w["nomenclature"],
            (w["personnel_name"] or "") if w["assigned_personnel_id"] else "",
        )
        for w in weapons
    ]


def sheet_count(cards: int, double_sided: bool) -> int:
    per_sheet = PER_SHEET_DOUBLE if double_sided else PER_PAGE_SINGLE
    return -(-cards // per_sheet)


class _Area:
    """Drawing on the current page, from a top-left origin, y downwards."""

    def __init__(self, pdf: PDF, x: float, top: float) -> None:
        self.pdf = pdf
        self.x = x
        self.top = top

    def _xy(self, x: float, y: float) -> tuple[float, float]:
        return self.x + x, self.pdf.height - (self.top + y)

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = _THIN) -> None:
        self.pdf.line(*self._xy(x1, y1), *self._xy(x2, y2), width)

    def text(self, x: float, y: float, text: str, size: float = 8, **style) -> None:
        """y is the baseline."""
        self.pdf.text(*self._xy(x, y), text, size, **style)

    def field(self, box: tuple[float, float, float], text: str) -> None:
        """One line, vertically centred in its field, made smaller if it
        wouldn't fit. Nothing is cut off."""
        if not text:
            return
        x, top, width = box
        size = _SIZE
        actual = text_width(text, size)
        if actual > width:
            size *= width / actual
        self.text(x, top + _FIELD_HEIGHT / 2 + 0.35 * size, text, size)


def _draw_front(area: _Area, card: Card) -> None:
    half = _FRAME / 2
    w, h = _FRAME_WIDTH, _FRAME_HEIGHT
    area.line(-half, 0, w + half, 0, _FRAME)
    area.line(-half, h, w + half, h, _FRAME)
    area.line(0, 0, 0, h, _FRAME)
    area.line(w, 0, w, h, _FRAME)

    area.text(80.441, 9.216, "EQUIPMENT RECEIPT", bold=True)
    area.line(1.196, 12.6, 244.139, 12.6, _MEDIUM)
    area.text(2.321, 20.716, "1. UNIT/ORGANIZATION")
    area.line(176.258, 12.6, 176.258, 37.202)
    area.text(178.798, 20.716, "2. RECEIPT NO.")
    area.line(1.196, 37.202, 244.136, 37.202)
    area.text(2.318, 44.964, "3. MATERIAL NO.")
    area.line(139.062, 37.202, 139.062, 61.2)
    area.text(141.59, 44.964, "4. SERIAL NO.")
    area.line(1.196, 61.2, 244.136, 61.2)
    area.text(2.318, 68.964, "5. ITEM DESCRIPTION")
    area.line(0, 84.6, 244.139, 84.6, _MEDIUM)
    area.text(2.318, 92.716, "6. ")
    area.text(11.214, 92.716, "I hereby acknowledge receipt of this equipment from", bold=True)
    area.line(2.071, 107.002, 147.572, 107.002)
    # Squeezed to fit, as on the official form.
    area.text(150.1, 103.817, "of this unit/organization.", bold=True, scale=95)
    area.line(1.196, 109.202, 244.136, 109.202)
    area.text(2.318, 116.964, "7. NAME")
    area.line(1.196, 132.602, 244.136, 132.602)
    area.text(2.318, 140.468, "8. SIGNATURE")
    area.line(176.998, 132.602, 176.998, h)
    area.text(178.798, 140.468, "9. GRADE")

    area.text(0, 169.298, "DA FORM 3749, DEC 2023", 10, bold=True)
    area.text(135.111, 166.139, "PREVIOUS EDITIONS ARE OBSOLETE", 6)
    area.text(192.783, 174.138, "APD AEM v1.00ES", 6)

    area.field(_UNIT, card.unit)
    area.field(_RECEIPT_NO, card.receipt_number)
    area.field(_MATERIAL_NO, card.material_number)
    area.field(_SERIAL_NO, card.serial_number)
    area.field(_DESCRIPTION, card.description)
    area.field(_FROM, ISSUED_FROM)
    area.field(_NAME, card.name)


def _draw_reverse(area: _Area) -> None:
    area.text(92.25, 9.216, "INSTRUCTIONS", bold=True)
    for y, number, lines in (
        (26.816, "1.", ("THIS CARD WILL BE SURRENDERED EACH TIME THIS", "EQUIPMENT IS ISSUED.")),
        (54.016, "2.", ("LOSS OF THIS CARD WILL BE REPORTED TO THE",
                        "UNIT COMMANDER OR ORGANIZATION'S DIRECTOR")),
    ):  # fmt: skip
        area.text(18.482, y, number)
        for i, line in enumerate(lines):
            area.text(36.482, y + 9.6 * i, line)
    area.text(36.482, 73.216, "IMMEDIATELY.", bold=True)
    area.line(0, 114.701, 244.501, 114.701)
    area.text(70.898, 122.64, "(Signature of Issuing Official)")
    area.text(1.154, 142.01, "For use of this form, see AR 710-4. The proponent agency is DCS, G-4.", 7)
    area.text(1.154, 167.718, "REVERSE OF DA FORM 3749, DEC 2023", bold=True, italic=True)
    area.text(192.667, 166.139, "APD AEM v1.00ES", 6)


def build_pdf(cards: list[Card], double_sided: bool = False) -> bytes:
    """Single-sided: four cards a page, each front beside its reverse, as on
    the official form. Double-sided: pages in pairs, eight fronts and then
    their reverses, for printing on both sides flipping on the long edge.
    Places left over on the last sheet stay empty."""
    pdf = PDF(TITLE)
    if not double_sided:
        for start in range(0, len(cards), PER_PAGE_SINGLE):
            pdf.add_page()
            for top, card in zip(_CARD_TOPS, cards[start : start + PER_PAGE_SINGLE]):
                _draw_front(_Area(pdf, _FRONT_X, top), card)
                _draw_reverse(_Area(pdf, _REVERSE_X, top))
        return pdf.to_bytes()

    places = [(x, top) for top in _CARD_TOPS for x in _COLUMNS]  # reading order
    for start in range(0, len(cards), PER_SHEET_DOUBLE):
        sheet = list(zip(places, cards[start : start + PER_SHEET_DOUBLE]))
        pdf.add_page()
        for (x, top), card in sheet:
            _draw_front(_Area(pdf, x, top), card)
        pdf.add_page()
        for (x, top), _card in sheet:
            # The reverse's left edge goes behind the front's right edge.
            _draw_reverse(_Area(pdf, PAGE_WIDTH - (x + _FRAME_WIDTH), top))
    return pdf.to_bytes()
