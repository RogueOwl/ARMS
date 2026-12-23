"""SF 701/702 screen: print a month's Activity Security Checklist (SF 701)
and Security Container Check Sheets (SF 702).

Everything typed here but the month and year is remembered. The month
defaults to this one, or to the next one during the last week of a month, when
next month's forms are printed. Room number defaults to "Arms Room". An SF 702
is printed for each container number, comma-separated; its DATE column is
always left blank.
"""

from __future__ import annotations

import calendar
from datetime import date

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, Label, Select, Static

from arms import db, sf701, sf702
from arms.button import Button
from arms.screens.print_modal import PrintModal

DEFAULT_ROOM = "Arms Room"
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)  # fmt: skip

# Input id: settings name.
_SETTINGS = {
    "division": "sf701_division",
    "room": "security_room",
    "building": "sf702_building",
    "containers": "sf702_containers",
    **{f"item_{n}": f"sf701_item_{n}" for n in range(1, sf701.ITEM_COUNT + 1)},
}


def default_month(today: date) -> tuple[int, int]:
    """(year, month) to print forms for: this month, or the next one in the
    last seven days of a month."""
    days = calendar.monthrange(today.year, today.month)[1]
    if today.day <= days - 7:
        return today.year, today.month
    if today.month == 12:
        return today.year + 1, 1
    return today.year, today.month + 1


def split_containers(text: str) -> list[str]:
    """Comma-separated container numbers, blanks and repeats left out."""
    containers: list[str] = []
    for part in text.split(","):
        part = part.strip()
        if part and part not in containers:
            containers.append(part)
    return containers


class PrintSF701Modal(PrintModal):
    job_title = sf701.TITLE
    short_name = "SF701"
    sides = "one-sided"

    def __init__(self, checklist: sf701.Checklist) -> None:
        super().__init__()
        self.checklist = checklist
        self.heading = f"Print an SF 701 for {checklist.month}."

    def build_pdf(self) -> bytes:
        return sf701.build_pdf(self.checklist)


class PrintSF702Modal(PrintModal):
    job_title = sf702.TITLE
    short_name = "SF702"
    # One container to a sheet, so none ends up on the back of another.
    sides = "one-sided"

    def __init__(self, sheets: list[sf702.CheckSheet]) -> None:
        super().__init__()
        self.sheets = sheets
        count = len(sheets)
        containers = ", ".join(sheet.container for sheet in sheets if sheet.container)
        self.heading = (
            f"Print {count} SF 702{'s' if count != 1 else ''} for {sheets[0].month}"
            + (f", for container{'s' if count != 1 else ''} {containers}." if containers else ".")
        )

    def build_pdf(self) -> bytes:
        return sf702.build_pdf(self.sheets)


class SecurityChecksScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        conn = self.app.conn
        year, month = default_month(date.today())

        def saved(field: str) -> str:
            return db.get_setting(conn, _SETTINGS[field], DEFAULT_ROOM if field == "room" else "")

        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Everything but the month and year is remembered.",
                classes="stats",
            )
            with Horizontal(classes="field-row"):
                yield Label("Month:")
                yield Select(
                    [(name, number) for number, name in enumerate(MONTHS, start=1)],
                    value=month, allow_blank=False, id="month",
                )  # fmt: skip
                yield Label("Year:")
                yield Input(str(year), type="integer", max_length=4, id="year")
            # Label and box side by side, to keep the screen short.
            for field, label, placeholder in (
                ("room", "Room number:", "Both forms; blank to write in"),
                ("division", "Division/Branch/Office:", "SF 701, e.g. HHC 1-22 IN"),
                ("building", "Building:", "SF 702"),
                ("containers", "Container number(s):", "SF 702, one each: 1, 2, 3"),
            ):
                with Horizontal(classes="field-row labeled"):
                    yield Label(label)
                    yield Input(saved(field), placeholder=placeholder, id=field)
            yield Label("SF 701 items, its left column (blank to write in):")
            for first in range(1, sf701.ITEM_COUNT + 1, 2):
                with Horizontal(classes="item-row"):
                    for n in (first, first + 1):
                        yield Input(saved(f"item_{n}"), placeholder=f"{n}.", id=f"item_{n}")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("SF &701...", id="print_701", variant="primary")
                yield Button("SF 70&2...", id="print_702", variant="primary")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#room", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        name = _SETTINGS.get(event.input.id or "")
        if name:
            db.set_setting(self.app.conn, name, event.value.strip())

    def _value(self, field: str) -> str:
        return self.query_one(f"#{field}", Input).value.strip()

    def _month(self) -> str | None:
        """"December 2026", or None after showing what's wrong."""
        year = self._value("year")
        if not (year.isdecimal() and 2000 <= int(year) <= 2099):
            self.query_one("#error", Label).update("Enter a year, such as 2027.")
            return None
        return f"{MONTHS[self.query_one('#month', Select).value - 1]} {year}"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        error = self.query_one("#error", Label)
        error.update("")
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "print_701":
            month = self._month()
            if month is None:
                return
            items = [self._value(f"item_{n}") for n in range(1, sf701.ITEM_COUNT + 1)]
            for n, item in enumerate(items, start=1):
                if not sf701.item_fits(item):
                    error.update(f"Item {n} is too long to fit on the form. Shorten it.")
                    return
            checklist = sf701.Checklist(self._value("division"), self._value("room"), month, items)
            self.app.push_screen(PrintSF701Modal(checklist))
        elif button_id == "print_702":
            month = self._month()
            if month is None:
                return
            sheets = [
                sf702.CheckSheet(self._value("room"), self._value("building"), container, month)
                for container in split_containers(self._value("containers")) or [""]
            ]
            self.app.push_screen(PrintSF702Modal(sheets))

    def action_go_back(self) -> None:
        self.app.pop_screen()
