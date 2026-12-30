"""The printed MAL: every weapon, grouped by nomenclature, as a PDF."""

from __future__ import annotations

import re

from arms import db
from arms.pdf import PAGE_HEIGHT, PAGE_WIDTH, PDF, text_width, wrap
from arms.screens.personnel import format_personnel_display

TITLE = "Master Authorization List"

_MARGIN = 36
_BOTTOM = _MARGIN + 18  # leaves room for the page number
_SIZE = 9.5
_HEADING_SIZE = 11
_LEADING = 12
_PAD = 4
_COLUMNS = (
    ("Stock #", 60),
    ("Serial", 95),
    ("Optic", 90),
    ("Optic Serial", 90),
    ("Assigned To", 125),
    ("Card Issued", 80),
)


def natural_key(text: str) -> list:
    """Sort key that compares digit runs as numbers, so 2 comes before 10
    even when stock numbers aren't zero-padded."""
    return [int(p) if i % 2 else p for i, p in enumerate(re.split(r"(\d+)", text.casefold()))]


def card_holder(weapon) -> str:
    """Who has this weapon's card, from a list_weapons_with_mal() row."""
    if not weapon["card_personnel_id"]:
        return ""
    return format_personnel_display(
        weapon["card_name"], weapon["card_rank"] or "", weapon["card_section"] or ""
    )


def card_issued(weapon) -> str:
    """When the weapon's card was issued, or "" if it isn't out. Also names who
    has it, if that isn't who the weapon is assigned to now."""
    if not weapon["card_personnel_id"]:
        return ""
    if weapon["card_personnel_id"] == weapon["assigned_personnel_id"]:
        return weapon["card_issued_at"]
    return f"{weapon['card_issued_at']} to {card_holder(weapon)}"


def mal_groups(conn) -> list[tuple[str, list[dict]]]:
    """[(nomenclature, rows)], ordered by name and then stock number. Names
    differing only in case or spacing share a group. Each row's "optics" is a
    list of (type, serial) - a weapon can have several in older data."""
    optics: dict[int, list[tuple[str, str]]] = {}
    for o in db.list_optics(conn):
        if o["assigned_item_id"]:
            optics.setdefault(o["assigned_item_id"], []).append((o["optic_type"], o["serial_number"]))

    groups: dict[str, tuple[str, list[dict]]] = {}
    for w in db.list_weapons_with_mal(conn):
        name = " ".join(w["nomenclature"].split())
        _, rows = groups.setdefault(name.casefold(), (name, []))
        rows.append(
            {
                "stock_number": w["stock_number"],
                "serial_number": w["serial_number"],
                "optics": optics.get(w["id"], []),
                "assigned_to": format_personnel_display(
                    w["personnel_name"], w["personnel_rank"] or "", w["personnel_section"] or ""
                )
                if w["assigned_personnel_id"]
                else "",
                "card_issued": card_issued(w),
            }
        )
    for _, rows in groups.values():
        rows.sort(key=lambda r: (natural_key(r["stock_number"]), natural_key(r["serial_number"])))
    return sorted(groups.values(), key=lambda g: natural_key(g[0]))


def _cell_lines(row: dict) -> list[list[str]]:
    """Wrapped lines for each column. Optic types and serials are padded to
    the same height per optic so each serial stays beside its own type."""
    widths = [width - 2 * _PAD for _, width in _COLUMNS]
    types: list[str] = []
    serials: list[str] = []
    for optic_type, serial in row["optics"]:
        type_lines = wrap(optic_type, _SIZE, widths[2])
        serial_lines = wrap(serial, _SIZE, widths[3])
        height = max(len(type_lines), len(serial_lines))
        types += type_lines + [""] * (height - len(type_lines))
        serials += serial_lines + [""] * (height - len(serial_lines))
    return [
        wrap(row["stock_number"], _SIZE, widths[0]),
        wrap(row["serial_number"], _SIZE, widths[1]),
        types,
        serials,
        wrap(row["assigned_to"], _SIZE, widths[4]),
        wrap(row["card_issued"], _SIZE, widths[5]),
    ]


def build_mal_pdf(conn) -> bytes:
    pdf = PDF(TITLE)
    date = db.now_str()
    right = PAGE_WIDTH - _MARGIN
    y = 0.0

    def new_page() -> None:
        nonlocal y
        pdf.add_page()
        y = PAGE_HEIGHT - _MARGIN - 14
        pdf.text(_MARGIN, y, TITLE, 15, bold=True)
        as_of = f"As of {date}"
        pdf.text(right - text_width(as_of, _SIZE), y, as_of, _SIZE)
        y -= 14

    def heading_lines(text: str) -> list[str]:
        # text_width() measures the regular weight; bold runs up to 25% wider.
        return wrap(text, _HEADING_SIZE * 1.25, right - _MARGIN - 2 * _PAD)

    def heading_height(lines: list[str]) -> float:
        return 14 * len(lines) + 4 + _LEADING + 4

    def draw_heading(lines: list[str]) -> None:
        """Shaded weapon name, then the column titles."""
        nonlocal y
        box_height = 14 * len(lines) + 4
        pdf.shaded_box(_MARGIN, y - box_height, right - _MARGIN, box_height)
        for i, line in enumerate(lines):
            pdf.text(_MARGIN + _PAD, y - 13 - 14 * i, line, _HEADING_SIZE, bold=True)
        y -= box_height
        x = _MARGIN
        for title, width in _COLUMNS:
            pdf.text(x + _PAD, y - _LEADING, title, _SIZE, bold=True)
            x += width
        y -= _LEADING + 4
        pdf.line(_MARGIN, y, right, y, width=1)

    new_page()
    groups = mal_groups(conn)
    if not groups:
        pdf.text(_MARGIN, y - _LEADING, "No weapons on file.", _SIZE)

    for name, rows in groups:
        for index, row in enumerate(rows):
            cells = _cell_lines(row)
            row_height = _LEADING * max(len(lines) for lines in cells) + 4
            if index == 0:
                # Never leave a heading alone at the foot of a page.
                heading = heading_lines(f"{name} ({len(rows)})")
                if y - 10 - heading_height(heading) - row_height < _BOTTOM:
                    new_page()
                else:
                    y -= 10
                draw_heading(heading)
            elif y - row_height < _BOTTOM:
                new_page()
                draw_heading(heading_lines(f"{name} (continued)"))
            x = _MARGIN
            for (_, width), lines in zip(_COLUMNS, cells):
                for i, line in enumerate(lines):
                    pdf.text(x + _PAD, y - _LEADING * (i + 1) + 1, line, _SIZE)
                x += width
            y -= row_height
            pdf.line(_MARGIN, y, right, y, width=0.25)

    for page in range(pdf.page_count):
        label = f"Page {page + 1} of {pdf.page_count}"
        pdf.text((PAGE_WIDTH - text_width(label, 8)) / 2, _MARGIN, label, 8, page=page)
    return pdf.to_bytes()
