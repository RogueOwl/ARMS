"""Personnel roster screen: list, quick-add, edit, (de)activate, merge."""

from __future__ import annotations

import re

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from arms import db
from arms.sortable import FilterInput, SortableDataTable

# Ranks are conventionally written in all-caps, 2-4 characters, sometimes
# with a digit (1LT, CPT, WO1, SSG, ...), which is enough to tell a leading
# rank token apart from a name typed in normal/title case. This is a
# heuristic, not a fixed rank list - "AL SMITH" would misparse as rank "AL",
# name "SMITH", but ranks aren't typed in all-caps by convention either, so
# that's an accepted edge case rather than something worth a lookup table for.
_RANK_PREFIX = re.compile(r"^([A-Z0-9]{2,4})\s+(\S.*)$")


def parse_rank_and_name(text: str) -> tuple[str, str]:
    """Split 'CPT Smith' into ('CPT', 'Smith'). If no all-caps rank-looking
    prefix is found, returns ('', text) - the whole input is the name."""
    text = text.strip()
    match = _RANK_PREFIX.match(text)
    if match and any(c.isalpha() for c in match.group(1)):
        return match.group(1), match.group(2).strip()
    return "", text


def format_personnel_display(full_name: str, rank: str, section: str) -> str:
    """'Rank Name (Section)', gracefully dropping whichever part is blank -
    used anywhere personnel show up outside the Personnel screen's own table
    (which already breaks rank/section into their own columns)."""
    display = f"{rank} {full_name}".strip() if rank else full_name
    if section:
        display += f" ({section})"
    return display


class AddPersonnelModal(ModalScreen[bool]):
    """Full name is the only required field, so this stays fast to use mid sign-out."""

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Personnel", classes="stats")
            yield Input(placeholder="Full name", id="full_name")
            yield Input(placeholder="Rank (optional)", id="rank")
            yield Input(placeholder="Section (optional)", id="section")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Add", variant="primary", id="add")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        full_name = self.query_one("#full_name", Input).value.strip()
        rank = self.query_one("#rank", Input).value.strip()
        section = self.query_one("#section", Input).value.strip()
        error = self.query_one("#error", Label)

        if not full_name:
            error.update("Full name is required.")
            return

        db.create_personnel(self.app.conn, full_name, rank, section)
        self.dismiss(True)


class EditPersonnelModal(ModalScreen[bool]):
    def __init__(self, personnel_row) -> None:
        super().__init__()
        self.personnel_row = personnel_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Edit Personnel - {self.personnel_row['full_name']}", classes="stats")
            yield Input(value=self.personnel_row["full_name"], placeholder="Full name", id="full_name")
            yield Input(value=self.personnel_row["rank"] or "", placeholder="Rank", id="rank")
            yield Input(value=self.personnel_row["section"] or "", placeholder="Section", id="section")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        full_name = self.query_one("#full_name", Input).value.strip()
        rank = self.query_one("#rank", Input).value.strip()
        section = self.query_one("#section", Input).value.strip()
        error = self.query_one("#error", Label)

        if not full_name:
            error.update("Full name is required.")
            return

        db.update_personnel(self.app.conn, self.personnel_row["id"], full_name, rank, section)
        self.dismiss(True)


class MergePersonnelModal(ModalScreen[bool]):
    """Merge the selected (duplicate) person into another one: their history
    and MAL assignments move over, then the duplicate is deleted."""

    def __init__(self, personnel_row) -> None:
        super().__init__()
        self.personnel_row = personnel_row

    def _label(self, p) -> str:
        # ID included - the whole point is telling apart identical names.
        label = f"#{p['id']} " + format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or "")
        return label if p["active"] else label + " [inactive]"

    def compose(self) -> ComposeResult:
        conn = self.app.conn
        signouts, mal = db.personnel_usage(conn, self.personnel_row["id"])
        others = [
            (self._label(p), p["id"])
            for p in db.list_personnel(conn, active_only=False)
            if p["id"] != self.personnel_row["id"]
        ]
        with Vertical(classes="form-box"):
            yield Static(
                f"Merge {self._label(self.personnel_row)} into another person.\n"
                f"Their {signouts} sign-out record(s) and {mal} MAL assignment(s) "
                "move to the person you pick, any blank rank/section there is "
                "filled in from this record, and this record is deleted.",
                classes="stats", markup=False,
            )
            yield Select(others, id="merge_target", prompt="Merge into...")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Merge", variant="error", id="merge")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        select = self.query_one("#merge_target", Select)
        if select.is_blank():
            self.query_one("#error", Label).update("Pick who to merge into.")
            return
        db.merge_personnel(self.app.conn, self.personnel_row["id"], select.value)
        self.dismiss(True)


class PersonnelScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield FilterInput("personnel_table", "Filter by name, rank, or section...")
            yield SortableDataTable(id="personnel_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Add Personnel", id="add", variant="primary")
                yield Button("Edit Selected", id="edit")
                yield Button("Toggle Active", id="toggle")
            # Second row: five buttons in one run off an 80-column terminal.
            with Horizontal(classes="actions"):
                yield Button("Merge Into...", id="merge", variant="warning")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#personnel_table", DataTable)
        table.add_columns("ID", "Name", "Rank", "Section", "Active")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#personnel_table", SortableDataTable)
        rows = []
        for p in db.list_personnel(self.app.conn, active_only=False):
            cells = (
                str(p["id"]), p["full_name"], p["rank"] or "", p["section"] or "",
                "Yes" if p["active"] else "No",
            )
            search = " ".join((p["full_name"], p["rank"] or "", p["section"] or ""))
            rows.append((cells, str(p["id"]), search))
        table.load_rows(rows)

    def _selected_personnel(self):
        table = self.query_one("#personnel_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_personnel(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddPersonnelModal(), self._on_modal_result)
        elif event.button.id == "edit":
            person = self._selected_personnel()
            if person is not None:
                self.app.push_screen(EditPersonnelModal(person), self._on_modal_result)
        elif event.button.id == "toggle":
            person = self._selected_personnel()
            if person is not None:
                db.set_personnel_active(self.app.conn, person["id"], not person["active"])
                self._reload()
        elif event.button.id == "merge":
            person = self._selected_personnel()
            if person is not None:
                self.app.push_screen(MergePersonnelModal(person), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
