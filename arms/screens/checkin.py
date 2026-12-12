"""Check-in screen: return a signed-out item."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static, Switch

from arms import db


class CheckinScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Select a signed-out item below, then record its return.", classes="stats")
            yield DataTable(id="checkouts_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Input(placeholder="Condition at check-in", id="condition_in")
                yield Input(placeholder="Notes (optional)", id="notes")
                with Horizontal():
                    yield Label("Send to maintenance:")
                    yield Switch(id="send_to_maintenance")
                yield Label("", id="error", classes="error")
                with Horizontal(classes="actions"):
                    yield Button("Check In", id="checkin", variant="primary")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#checkouts_table", DataTable)
        table.add_columns("ID", "Serial", "Nomenclature", "Borrower", "Checked Out At")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#checkouts_table", DataTable)
        table.clear()
        for c in db.list_open_checkouts(self.app.conn):
            table.add_row(
                str(c["id"]), c["serial_number"], c["nomenclature"],
                c["borrower_name"], c["checked_out_at"], key=str(c["id"]),
            )

    def _selected_checkout_id(self) -> int | None:
        table = self.query_one("#checkouts_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return int(row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "checkin":
            self._do_checkin()

    def _do_checkin(self) -> None:
        checkout_id = self._selected_checkout_id()
        error = self.query_one("#error", Label)
        if checkout_id is None:
            error.update("Select a signed-out item to check in.")
            return

        condition_in = self.query_one("#condition_in", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        send_to_maintenance = self.query_one("#send_to_maintenance", Switch).value

        db.close_checkout(
            self.app.conn, checkout_id, self.app.current_user["id"],
            condition_in, notes, send_to_maintenance,
        )
        self._reload()
        self.query_one("#condition_in", Input).value = ""
        self.query_one("#notes", Input).value = ""
        self.query_one("#send_to_maintenance", Switch).value = False

    def action_go_back(self) -> None:
        self.app.pop_screen()
