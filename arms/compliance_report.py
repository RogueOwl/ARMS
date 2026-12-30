"""The compliance checklist's shortcomings as a PDF: every NO-GO, how to fix
it, and the guides that go with that.

Like the checklist's results, it lists the room's weaknesses, but on paper or
in a file that isn't encrypted. None of the checklist's text may be in here:
which guides are printed is in compliance.dat ("print").
"""

from __future__ import annotations

from arms import compliance, db
from arms.compliance import Checklist, Item, Mark
from arms.pdf import PAGE_HEIGHT, PAGE_WIDTH, PDF, text_width, wrap

TITLE = "Arms Room Shortcomings"
WARNING = "Shows the arms room's weaknesses: keep it locked up, and shred it when it's no longer needed."

_MARGIN = 54
_RIGHT = PAGE_WIDTH - _MARGIN
_BOTTOM = _MARGIN + 22  # leaves room for the footer
_SIZE = 10
_PAD = 4


def shortcomings(conn, checklist: Checklist) -> list[tuple[Item, Mark]]:
    marks = checklist.marks(conn)
    return [(item, marks[item.id]) for item in checklist.items if item.id in marks and marks[item.id].result == "NO-GO"]


def _wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
    # wrap() measures the regular weight; bold runs up to 25% wider.
    return wrap(text, size * 1.25 if bold else size, width)


class _Page:
    """Text flowing down the pages, from self.y."""

    def __init__(self) -> None:
        self.pdf = PDF(TITLE)
        self.y = 0.0
        self.new_page()

    def new_page(self) -> None:
        self.pdf.add_page()
        self.y = PAGE_HEIGHT - _MARGIN

    def need(self, height: float) -> None:
        """Start a new page unless there's this much room left."""
        if self.y - height < _BOTTOM:
            self.new_page()

    def text(
        self, text: str, size: float = _SIZE, bold: bool = False, indent: float = 0, bullet: str = "", after: float = 4,
    ) -> None:  # fmt: skip
        """A paragraph. bullet goes to the left of its first line."""
        x = _MARGIN + indent
        leading = size * 1.25
        for number, line in enumerate(_wrap(text, size, _RIGHT - x, bold)):
            self.need(leading)
            self.y -= leading
            if bullet and number == 0:
                self.pdf.text(x - 16, self.y, bullet, size)
            self.pdf.text(x, self.y, line, size, bold=bold)
        self.y -= after

    def label(self, text: str, indent: float = 0) -> None:
        self.need(3 * _SIZE * 1.25)  # not alone at the foot of a page
        self.text(text, bold=True, indent=indent, after=1)

    def heading(self, text: str, room: float = 90) -> None:
        lines = _wrap(text, 12, _RIGHT - _MARGIN - 2 * _PAD, bold=True)
        height = 15 * len(lines) + 5
        self.need(height + room)
        self.y -= 6
        self.pdf.shaded_box(_MARGIN, self.y - height, _RIGHT - _MARGIN, height)
        for number, line in enumerate(lines):
            self.pdf.text(_MARGIN + _PAD, self.y - 14 - 15 * number, line, 12, bold=True)
        self.y -= height + 5

    def table(self, rows: list[list[str]], weights: list[float] | None = None) -> None:
        """The first row is the column titles, repeated on each page."""
        columns = range(len(rows[0]))
        size, leading = 9, 11
        if weights is None:
            # By how much text they have, but none too narrow.
            weights = [min(max(max(len(row[c]) for row in rows), 6), 60) for c in columns]
        widths = [(_RIGHT - _MARGIN) * weight / sum(weights) for weight in weights]

        def lines_of(row: list[str], bold: bool = False) -> list[list[str]]:
            return [
                [line for part in cell.split("\n") for line in _wrap(part, size, width - 2 * _PAD, bold)]
                for cell, width in zip(row, widths)
            ]

        def draw(cells: list[list[str]], bold: bool = False) -> None:
            x = _MARGIN
            for lines, width in zip(cells, widths):
                for number, line in enumerate(lines):
                    self.pdf.text(x + _PAD, self.y - leading * (number + 1), line, size, bold=bold)
                x += width
            self.y -= leading * max(map(len, cells)) + 5
            self.pdf.line(_MARGIN, self.y, _RIGHT, self.y, width=1 if bold else 0.25)

        titles = lines_of(rows[0], bold=True)
        for number, row in enumerate(rows[1:]):
            cells = lines_of(row)
            height = leading * max(map(len, cells)) + 5
            if number == 0:
                self.need(height + 30)
                draw(titles, bold=True)
            elif self.y - height < _BOTTOM:
                self.new_page()
                draw(titles, bold=True)
            draw(cells)
        self.y -= 8

    def finish(self) -> bytes:
        for page in range(self.pdf.page_count):
            for y, text in ((_MARGIN - 4, WARNING), (_MARGIN - 15, f"Page {page + 1} of {self.pdf.page_count}")):
                self.pdf.text((PAGE_WIDTH - text_width(text, 8)) / 2, y, text, 8, page=page)
        return self.pdf.to_bytes()


def build_pdf(conn, checklist: Checklist, guides: bool = True) -> bytes:
    found = shortcomings(conn, checklist)
    page = _Page()
    page.text(f"{TITLE} - {db.now_str()}", 16, bold=True, after=4)
    page.text(_summary(conn, checklist, len(found)), after=8)
    # Those to be fixed before leaving the room come first in this list.
    rows = [
        [item.number, item.title, "NOW" if item.now else ""]
        for item, _ in sorted(found, key=lambda pair: not pair[0].now)
    ]
    page.table([["No.", "Check that failed", "Fix"], *rows], [1, 10, 1.2])
    if any(item.now for item, _ in found):
        page.text("NOW: fix it or guard the room before you leave.", bold=True)

    section = ""
    for item, mark in found:
        if item.section != section:
            section = item.section
            page.heading(section)
            if item.intro:
                page.text(checklist.text(item.intro, titles=True), after=8)
        _shortcoming(page, checklist, item, mark)

    if guides:
        for guide in checklist.guides:
            if guide.get("print"):
                _guide(page, checklist, guide)
    return page.finish()


def _summary(conn, checklist: Checklist, count: int) -> str:
    """Also says what isn't in it, so that it doesn't look complete when it isn't."""
    marks = checklist.marks(conn)
    unchecked = overdue = 0
    for item in checklist.items:
        mark = marks.get(item.id, Mark())
        if compliance.is_overdue(item, mark):
            overdue += 1
        elif not mark.result:
            unchecked += 1
    text = f"{count} of {len(checklist.items)} checks {'is' if count == 1 else 'are'} NO-GO."
    left_out = [f"{unchecked} not checked yet"] if unchecked else []
    left_out += [f"{overdue} overdue to be checked again"] if overdue else []
    return text + (f" Not in this list: {' and '.join(left_out)}." if left_out else "")


def _shortcoming(page: _Page, checklist: Checklist, item: Item, mark: Mark) -> None:
    page.need(80)
    # Titles say how it should be, so it must say that it isn't.
    page.text(f"{item.number} {item.title} - NO-GO{', fix NOW' if item.now else ''}", 11, bold=True, after=2)
    if mark.note:
        page.label("Found", 12)
        page.text(mark.note, indent=12)
    page.label("Required", 12)
    page.text(item.check, indent=12, after=1)
    page.text("; ".join(checklist.describe(reference) for reference in item.references), 8.5, indent=12)
    page.label("How to fix it", 12)
    for number, line in enumerate(item.fix, start=1):
        page.text(checklist.text(line, titles=True), indent=28, bullet=f"{number}.", after=2)
    if mark.by:
        page.y -= 2
        page.text(f"Marked by {mark.by} on {mark.at}", 8.5, indent=12)
    page.y -= 8


def _guide(page: _Page, checklist: Checklist, guide: dict) -> None:
    page.heading(f"Guide: {guide['title']}")
    for kind, content in guide["blocks"]:
        if kind == "table":
            page.table([[checklist.text(cell, titles=True) for cell in row] for row in content])
        elif kind in ("list", "steps"):
            for number, line in enumerate(content, start=1):
                bullet = f"{number}." if kind == "steps" else "-"
                page.text(checklist.text(line, titles=True), indent=16, bullet=bullet, after=3)
            page.y -= 4
        elif kind == "heading":
            page.label(content)
        else:
            page.text(checklist.text(content, titles=True), after=6)
