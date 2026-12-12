"""Borrower roster screen: list, add, (de)activate."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static

from arms import db


class AddBorrowerModal(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Borrower", classes="stats")
            yield Input(placeholder="Full name", id="full_name")
            yield Input(placeholder="Rank (optional)", id="rank")
            yield Input(placeholder="Unit (optional)", id="unit")
            yield Input(placeholder="ID number (optional)", id="id_number")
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
        unit = self.query_one("#unit", Input).value.strip()
        id_number = self.query_one("#id_number", Input).value.strip()
        error = self.query_one("#error", Label)

        if not full_name:
            error.update("Full name is required.")
            return

        db.create_borrower(self.app.conn, full_name, rank, unit, id_number)
        self.dismiss(True)


class BorrowersScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield DataTable(id="borrowers_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Add Borrower", id="add", variant="primary")
                yield Button("Toggle Active", id="toggle")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#borrowers_table", DataTable)
        table.add_columns("ID", "Name", "Rank", "Unit", "ID Number", "Active")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#borrowers_table", DataTable)
        table.clear()
        for b in db.list_borrowers(self.app.conn, active_only=False):
            table.add_row(
                str(b["id"]), b["full_name"], b["rank"] or "", b["unit"] or "",
                b["id_number"] or "", "Yes" if b["active"] else "No", key=str(b["id"]),
            )

    def _selected_borrower(self):
        table = self.query_one("#borrowers_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        for b in db.list_borrowers(self.app.conn, active_only=False):
            if b["id"] == int(row_key.value):
                return b
        return None

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddBorrowerModal(), self._on_modal_result)
        elif event.button.id == "toggle":
            borrower = self._selected_borrower()
            if borrower is not None:
                db.set_borrower_active(self.app.conn, borrower["id"], not borrower["active"])
                self._reload()

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
