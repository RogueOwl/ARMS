"""Compliance checklist: what an arms room must have, how to fix what it
lacks, and the results so far. See arms.compliance for how it's protected.

Every screen here asks for the checklist again (_Protected.checklist()) before
showing or saving anything, as it may only be used while the regulations it
comes from are in the publications folder.
"""

from __future__ import annotations

from pathlib import Path

from rich import box
from rich.console import Group
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.coordinate import Coordinate
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, OptionList, Static, Switch
from textual.widgets.option_list import Option

from arms import compliance, compliance_report, db, documents, publications
from arms.button import Button
from arms.compliance import Checklist, Item, Mark, Reference
from arms.screens.armorers import ConfirmModal
from arms.screens.print_modal import PrintModal
from arms.sortable import FilterInput, SortableDataTable
from arms.toggle import TextSwitch

_SHOWN = ("All", "To do", "NO-GO")


class _Number(str):
    """Sorts 2.1 before 10.1."""

    def __lt__(self, other: str) -> bool:
        return [int(part) for part in self.split(".")] < [int(part) for part in other.split(".")]


class _Protected(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def _folder(self) -> Path:
        return documents.documents_dir(self.app.db_path, publications.FOLDER)

    def checklist(self) -> Checklist | None:
        """None if it's locked by now: then this screen is on its way out."""
        try:
            return compliance.unlock(self._folder())
        except compliance.Locked:
            self.call_later(self._leave)
            return None

    def _leave(self) -> None:
        if self.app.screen is self:
            self.app.pop_screen()

    def on_screen_resume(self) -> None:
        self.checklist()

    def action_go_back(self) -> None:
        self.app.pop_screen()


class PickModal(ModalScreen[int]):
    """Choose one of a few lines; -1 for none."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title: str, choices: list[str]) -> None:
        super().__init__()
        self.title_text = title
        self.choices = choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Label(self.title_text)
            yield OptionList(*[Option(escape(choice)) for choice in self.choices], id="choices")
            with Horizontal(classes="actions"):
                yield Button("&Open", id="open", variant="primary")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#choices", OptionList).highlighted = 0

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_index)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self.query_one(OptionList).highlighted if event.button.id == "open" else -1)

    def action_cancel(self) -> None:
        self.dismiss(-1)


class PrintShortcomingsModal(PrintModal):
    # Neither the print queue nor the file's name says what it is.
    job_title = "Checklist"
    short_name = "Checklist"
    double_sided_setting = "compliance_double_sided"
    guides_setting = "compliance_print_guides"

    def __init__(self, folder: Path, count: int) -> None:
        super().__init__()
        self.folder = folder
        self.heading = (
            f"Print {count} shortcoming{'' if count == 1 else 's'}, with how to fix {'it' if count == 1 else 'them'}.\n"
            "[b]It shows the room's weaknesses[/b], and unlike in ARMS, a saved PDF isn't encrypted. "
            "Keep it locked up."
        )

    def compose_options(self) -> ComposeResult:
        with Horizontal(classes="field-row"):
            yield Label("Add the guides on shortcomings:")
            yield TextSwitch(db.get_setting(self.app.conn, self.guides_setting, "on") == "on", id="print_guides")

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if event.switch.id == "print_guides":
            db.set_setting(self.app.conn, self.guides_setting, "on" if event.value else "off")

    def build_pdf(self) -> bytes:
        try:
            checklist = compliance.unlock(self.folder)
        except compliance.Locked:
            raise ValueError("The checklist is locked: a regulation it needs is gone from Publications.") from None
        return compliance_report.build_pdf(self.app.conn, checklist, self.query_one("#print_guides", Switch).value)


class ComplianceScreen(_Protected):
    def __init__(self) -> None:
        super().__init__()
        self._shown = 0  # in _SHOWN
        self._current = ""  # the item last opened

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="compliance_panel"):
            # markup=False: shows file names.
            yield Label("", id="compliance_status", markup=False)
            with Vertical(id="compliance_body"):
                yield FilterInput("compliance_table", "Filter checks...")
                yield SortableDataTable(id="compliance_table", cursor_type="row")
            with Horizontal(classes="actions compact"):
                yield Button("&Open", id="open_item", variant="primary")
                yield Button("S&how: All", id="show")
                yield Button("&Guides...", id="guides")
                yield Button("&Print...", id="print_shortcomings")
                yield Button("&Start Over", id="start_over", variant="error")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#compliance_table", DataTable).add_columns("No.", "Check", "Result", "Due", "Note")
        self._reload()
        if self.query_one("#compliance_body").display:
            self.query_one("#compliance_table").focus()

    def on_screen_resume(self) -> None:
        self._reload()

    def checklist(self) -> Checklist | None:
        """This one stays, and says what's missing."""
        try:
            checklist, message = compliance.unlock(self._folder()), ""
        except compliance.Locked as exc:
            checklist, message = None, str(exc)
            self.query_one("#compliance_table", SortableDataTable).load_rows([])
            self.query_one("#compliance_status", Label).update(message)
        self.query_one("#compliance_body").display = checklist is not None
        for button in self.query(Button):
            if button.id != "back":
                button.display = checklist is not None
        if checklist is None:
            self.query_one("#back").focus()
        return checklist

    def _reload(self) -> None:
        checklist = self.checklist()
        if checklist is None:
            return
        table = self.query_one("#compliance_table", SortableDataTable)
        if not self._current and table.row_count:
            self._current = self._row_key(table.cursor_row)
        marks = checklist.marks(self.app.conn)
        shown = _SHOWN[self._shown]
        rows = []
        counts = dict.fromkeys(("", *compliance.RESULTS), 0)
        overdue_count = 0
        for item in checklist.items:
            mark = marks.get(item.id, Mark())
            overdue = compliance.is_overdue(item, mark)
            overdue_count += overdue
            counts["" if overdue else mark.result] += 1
            if (shown == "To do" and mark.result and not overdue) or (shown == "NO-GO" and mark.result != "NO-GO"):
                continue
            title = escape(item.title) + (" [b](NOW)[/b]" if item.now else "")
            result = "OVERDUE" if overdue else mark.result
            result = f"[b]{result}[/b]" if result in ("NO-GO", "OVERDUE") else result
            search = f"{item.number} {item.title} {item.section} {item.check} {mark.note}"
            rows.append(((_Number(item.number), title, result, compliance.due(item, mark), escape(mark.note)), item.id, search))
        table.load_rows(rows)
        if self._current in table.rows:
            table.move_cursor(row=table.get_row_index(self._current))
        self._current = ""
        self.query_one("#compliance_status", Label).update(
            f"{len(checklist.items)} checks: {counts['GO']} GO, {counts['NO-GO']} NO-GO, {counts['N/A']} N/A, "
            f"{counts['']} to do{f' ({overdue_count} overdue)' if overdue_count else ''}. If one marked NOW fails, fix it or guard the room before you leave."
        )

    def _row_key(self, row: int) -> str:
        table = self.query_one("#compliance_table", DataTable)
        return table.coordinate_to_cell_key(Coordinate(row, 0)).row_key.value

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self._open()

    def _open(self) -> None:
        table = self.query_one("#compliance_table", DataTable)
        if table.row_count and self.checklist():
            # In the order they're shown, so that Next goes to the next one here.
            order = [self._row_key(row) for row in range(table.row_count)]
            self.app.push_screen(ItemScreen(order, table.cursor_row, self._viewed))

    def _viewed(self, item_id: str) -> None:
        self._current = item_id

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "open_item":
            self._open()
        elif button_id == "show":
            self._shown = (self._shown + 1) % len(_SHOWN)
            event.button.label = f"S&how: {_SHOWN[self._shown]}"
            self._reload()
        elif button_id == "guides":
            if checklist := self.checklist():
                titles = [guide["title"] for guide in checklist.guides]
                self.app.push_screen(PickModal("Guides", titles), self._open_guide)
        elif button_id == "print_shortcomings":
            if checklist := self.checklist():
                count = len(compliance_report.shortcomings(self.app.conn, checklist))
                if count:
                    self.app.push_screen(PrintShortcomingsModal(self._folder(), count))
                else:
                    self.notify("There's nothing to print: no check is marked NO-GO.")
        elif button_id == "start_over":
            message = (
                "Start over? This clears every result and note, for all armorers. It can't be undone. "
                "The dates that checks were last done are kept, so they're still due on time."
            )
            self.app.push_screen(ConfirmModal(message, "C&lear All"), self._start_over)

    def _open_guide(self, index: int | None) -> None:
        if index is not None and index >= 0:
            self.app.push_screen(GuideScreen(index))

    def _start_over(self, confirmed: bool | None) -> None:
        if confirmed and (checklist := self.checklist()):
            checklist.start_over(self.app.conn)
            self._reload()


class _TextScreen(_Protected):
    """Something of the checklist to read, whose references can be opened."""

    def text_area(self) -> ComposeResult:
        # markup=False: shows user names.
        yield Label("", id="compliance_heading", markup=False)
        with VerticalScroll(id="compliance_scroll", can_focus=True):
            yield Static(id="compliance_text")

    def show_text(self, heading: str, *parts) -> None:
        self.query_one("#compliance_heading", Label).update(heading)
        self.query_one("#compliance_text", Static).update(Group(*parts))
        self.query_one("#compliance_scroll").scroll_home(animate=False)

    def list_references(self, checklist: Checklist) -> list[Reference]:
        raise NotImplementedError

    def pick_reference(self) -> None:
        if checklist := self.checklist():
            references = self.list_references(checklist)
            if len(references) == 1:
                self._open_reference(references[0])
            elif references:
                self.app.push_screen(
                    PickModal("Open the regulation at:", [checklist.describe(r) for r in references]),
                    lambda index: self._open_reference(references[index]) if index is not None and index >= 0 else None,
                )

    def _open_reference(self, reference: Reference) -> None:
        from arms.screens.publications import ReaderScreen

        checklist = self.checklist()
        if checklist is None:
            return
        path = checklist.find_publication(self._folder(), reference)
        if path is None:
            name = checklist.publications[reference.publication][0]
            self.notify(
                f"The {name} that this refers to isn't in Publications, or is another edition.",
                severity="warning",
            )
            return
        self.app.push_screen(ReaderScreen(path, reference.page, reference.phrase))


def _list(checklist: Checklist, lines, numbered: bool = False) -> Table:
    """With the lines after the first indented."""
    grid = Table.grid(padding=(0, 1))
    for number, line in enumerate(lines, start=1):
        grid.add_row(f"{number}." if numbered else "-", Text(checklist.text(line)))
    return grid


class ItemScreen(_TextScreen):
    def __init__(self, order: list[str], index: int, viewed) -> None:
        super().__init__()
        self.order = order  # item ids
        self.index = index
        self.viewed = viewed  # told which one is shown
        self._saved_note = ""
        self._start_date = ""  # what the date was filled in with

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="compliance_item"):
            yield from self.text_area()
            with Horizontal(classes="compact", id="compliance_note"):
                yield Input(placeholder="Note", id="note", max_length=compliance.MAX_NOTE)
                yield Label("Done:", id="done_label")
                yield Input(id="done", max_length=10)
                yield Button("Pre&vious", id="previous")
                yield Button("Ne&xt", id="next")
            with Horizontal(classes="compact", id="compliance_marks"):
                yield Button("&GO", id="mark_go", variant="success")
                yield Button("N&O-GO", id="mark_no_go", variant="error")
                yield Button("&N/A", id="mark_na")
                yield Button("C&lear", id="mark_clear")
                yield Button("&Regulation", id="reference")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self._show()
        self.query_one("#compliance_scroll").focus()

    def _item(self, checklist: Checklist) -> Item:
        return next(item for item in checklist.items if item.id == self.order[self.index])

    def _show(self) -> None:
        checklist = self.checklist()
        if checklist is None:
            return
        item = self._item(checklist)
        self.viewed(item.id)
        mark = checklist.marks(self.app.conn).get(item.id, Mark())
        self._saved_note = mark.note
        self.query_one("#note", Input).value = mark.note
        # GO saves this date. It's today's even if there's one already, which
        # is shown above: pressing GO again means that it was done again.
        self._start_date = db.now_str()
        self.query_one("#done", Input).value = self._start_date
        self.query_one("#done").display = self.query_one("#done_label").display = bool(item.every)
        self.query_one("#previous").disabled = self.index == 0
        self.query_one("#next").disabled = self.index == len(self.order) - 1
        overdue = compliance.is_overdue(item, mark)
        result = f"{'OVERDUE' if overdue else mark.result or 'Not checked'}{f' ({mark.by}, {mark.at})' if mark.by else ''}"
        title = Text(f"{item.number} {item.title}", style="bold")
        parts = [title, Text(item.check + "\n")]
        if item.now:
            parts.append(Text("NOW: if this fails, fix it or guard the room before you leave.\n", style="bold"))
        parts.append(Text("When: " + item.when + (f"  |  Applies to: {item.applies}" if item.applies else "")))
        if done := compliance.last_done(item, mark):
            due = compliance.due(item, mark)
            line = f"Last done: {done}" + (f"  |  {'OVERDUE since' if overdue else 'Due again'}: {due}" if due else "")
            parts.append(Text(line, style="bold" if overdue else ""))
        parts.append(Text("\nRegulation", style="bold"))
        parts += [Text(checklist.describe(reference)) for reference in item.references]
        parts += [Text("\nHow to fix it", style="bold"), _list(checklist, item.fix)]
        if item.intro:
            parts += [Text(f"\nAbout {item.section}", style="bold"), Text(checklist.text(item.intro))]
        self.show_text(f"{item.section}  |  {self.index + 1} of {len(self.order)}  |  {result}", *parts)

    def list_references(self, checklist: Checklist) -> list[Reference]:
        item = self._item(checklist)
        return list(dict.fromkeys([*item.references, *checklist.references(" ".join([*item.fix, item.intro]))]))

    def _save(self, result: str | None = None) -> bool:
        """Without a result, only a note that was changed."""
        note = self.query_one("#note", Input).value.strip()
        typed = self.query_one("#done", Input).value
        if result is None and typed != self._start_date:
            self.notify("The date you changed wasn't saved. Only GO saves it.", severity="warning")
        if result is None and note == self._saved_note:
            return True
        checklist = self.checklist()
        if checklist is None:
            return False
        item = self._item(checklist)
        mark = checklist.marks(self.app.conn).get(item.id, Mark())
        done = compliance.last_done(item, mark)
        if result is None:
            result = mark.result
        elif result == "GO" and item.every:
            done = db.parse_date(typed) or ""
            if not done or done > db.now_str():
                self.notify("Enter the day it was done as YYYY-MM-DD, not later than today.", severity="error")
                self.query_one("#done").focus()
                return False
        elif not result:
            done = ""  # Clear
        user = self.app.current_user["username"]
        checklist.set_mark(self.app.conn, item, Mark(result, note, user, db.now_str(), done))
        self._saved_note = note
        return True

    def _go(self, step: int) -> None:
        if 0 <= self.index + step < len(self.order):
            self.index += step
        self._show()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "done":
            self.query_one("#mark_go").focus()
        elif self._save():
            self._show()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "back":
            self.action_go_back()
        elif button_id == "reference":
            self.pick_reference()
        elif button_id in ("previous", "next"):
            if self._save():
                self._go(-1 if button_id == "previous" else 1)
        elif button_id == "mark_clear":
            if self._save(""):
                self._show()
        else:
            result = {"mark_go": "GO", "mark_no_go": "NO-GO", "mark_na": "N/A"}[button_id]
            if self._save(result):
                # A NO-GO stays, to show how to fix it.
                self._go(0 if result == "NO-GO" else 1)

    def action_go_back(self) -> None:
        if self._save():
            self.app.pop_screen()


class GuideScreen(_TextScreen):
    def __init__(self, index: int) -> None:
        super().__init__()
        self.index = index

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="compliance_guide"):
            yield from self.text_area()
            with Horizontal(classes="compact", id="compliance_marks"):
                yield Button("&Regulation", id="reference")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#compliance_scroll").focus()
        checklist = self.checklist()
        if checklist is None:
            return
        guide = checklist.guides[self.index]
        parts = []
        for kind, content in guide["blocks"]:
            if kind == "table":
                table = Table(box=box.SIMPLE_HEAD, show_lines=False, padding=(0, 1, 1, 0), expand=True)
                for heading in content[0]:
                    table.add_column(Text(heading))
                for row in content[1:]:
                    table.add_row(*[Text(checklist.text(cell)) for cell in row])
                parts.append(table)
            elif kind in ("list", "steps"):
                parts += [_list(checklist, content, numbered=kind == "steps"), Text()]
            else:
                parts.append(Text(checklist.text(content) + "\n", style="bold" if kind == "heading" else ""))
        self.show_text(guide["title"], *parts)

    def list_references(self, checklist: Checklist) -> list[Reference]:
        return checklist.references(str(checklist.guides[self.index]["blocks"]))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        else:
            self.pick_reference()
