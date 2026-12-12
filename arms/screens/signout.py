"""Sign-out screen: sign an item out to a person."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from arms import db
from arms.screens.personnel import AddPersonnelModal


class SignOutScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Select an item below, then fill in the sign-out details.", classes="stats")
            yield DataTable(id="items_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Select([], id="personnel", prompt="Select personnel")
                yield Button("New Personnel...", id="new_personnel")
                yield Input(placeholder="Expected return (optional, e.g. 2026-12-19)", id="expected_return")
                yield Input(placeholder="Condition at sign-out (e.g. serviceable)", id="condition_out")
                yield Input(placeholder="Notes (optional)", id="notes")
                yield Label("", id="error", classes="error")
                with Horizontal(classes="actions"):
                    yield Button("Sign Out", id="signout", variant="primary")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#items_table", DataTable)
        table.add_columns("ID", "Serial", "Nomenclature", "Category")
        self._reload_items()
        self._reload_personnel()

    def on_screen_resume(self) -> None:
        self._reload_items()
        self._reload_personnel()

    def _reload_items(self) -> None:
        table = self.query_one("#items_table", DataTable)
        table.clear()
        for item in db.list_items(self.app.conn, status="in_arms_room"):
            table.add_row(
                str(item["id"]), item["serial_number"], item["nomenclature"],
                item["category"] or "", key=str(item["id"]),
            )

    def _reload_personnel(self) -> None:
        select = self.query_one("#personnel", Select)
        options = [(p["full_name"], p["id"]) for p in db.list_personnel(self.app.conn)]
        select.set_options(options)

    def _selected_item(self):
        table = self.query_one("#items_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_item(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "new_personnel":
            self.app.push_screen(AddPersonnelModal(), self._on_personnel_added)
        elif event.button.id == "signout":
            self._do_signout()

    def _on_personnel_added(self, result: bool) -> None:
        if result:
            self._reload_personnel()

    def _do_signout(self) -> None:
        error = self.query_one("#error", Label)
        item = self._selected_item()
        personnel_id = self.query_one("#personnel", Select).value

        if item is None:
            error.update("Select an item to sign out.")
            return
        if personnel_id is None or personnel_id == Select.BLANK:
            error.update("Select personnel.")
            return

        expected_return = self.query_one("#expected_return", Input).value.strip() or None
        condition_out = self.query_one("#condition_out", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()

        db.open_signout(
            self.app.conn, item["id"], personnel_id, self.app.current_user["id"],
            expected_return, condition_out, notes,
        )
        self.app.pop_screen()

    def action_go_back(self) -> None:
        self.app.pop_screen()
