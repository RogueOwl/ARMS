"""Sign-in screen: return a signed-out weapon."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static, Switch

from arms import db
from arms.screens.personnel import format_personnel_display
from arms.sortable import FilterInput, SortableDataTable


class SignInScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Select a signed-out weapon below, then record its return.", classes="stats")
            yield FilterInput("signouts_table", "Filter by stock #, serial, or personnel name...")
            yield SortableDataTable(id="signouts_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Input(placeholder="Signed in on (YYYY-MM-DD)", id="signed_in_at")
                yield Input(placeholder="Condition at sign-in", id="condition_in")
                yield Input(placeholder="Notes (optional)", id="notes")
                with Horizontal(classes="field-row"):
                    yield Label("Send to maintenance:")
                    yield Switch(id="send_to_maintenance")
                yield Input(
                    placeholder="Maintenance issue (required if sending to maintenance)",
                    id="maintenance_description",
                )
                yield Label("", id="error", classes="error")
                with Horizontal(classes="actions"):
                    yield Button("Sign In", id="signin", variant="primary")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#signouts_table", DataTable)
        table.add_columns("Stock #", "Serial", "Nomenclature", "Personnel", "Signed Out At")
        self.query_one("#signed_in_at", Input).value = db.now_str()
        # Hidden (not just disabled) until "Send to maintenance" is checked -
        # it's only ever relevant then, and the form is tall enough already
        # without carrying its height in the common case where it isn't used.
        self.query_one("#maintenance_description", Input).display = False
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#signouts_table", SortableDataTable)
        rows = []
        for s in db.list_open_signouts(self.app.conn):
            personnel_display = format_personnel_display(
                s["personnel_name"], s["personnel_rank"] or "", s["personnel_section"] or ""
            )
            cells = (
                s["stock_number"], s["serial_number"], s["nomenclature"],
                personnel_display, s["signed_out_at"],
            )
            search = " ".join((s["stock_number"], s["serial_number"], s["nomenclature"], personnel_display))
            rows.append((cells, str(s["id"]), search))
        table.load_rows(rows)

    def _selected_signout_id(self) -> int | None:
        table = self.query_one("#signouts_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return int(row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "signin":
            self._do_signin()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if event.switch.id != "send_to_maintenance":
            return
        description = self.query_one("#maintenance_description", Input)
        description.display = event.value
        if not event.value:
            description.value = ""

    def _do_signin(self) -> None:
        signout_id = self._selected_signout_id()
        error = self.query_one("#error", Label)
        if signout_id is None:
            error.update("Select a signed-out weapon to sign in.")
            return

        send_to_maintenance = self.query_one("#send_to_maintenance", Switch).value
        maintenance_description = self.query_one("#maintenance_description", Input).value.strip()
        if send_to_maintenance and not maintenance_description:
            error.update("Describe the issue to send this weapon to maintenance.")
            return

        signed_in_at = self.query_one("#signed_in_at", Input).value.strip() or db.now_str()
        condition_in = self.query_one("#condition_in", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()

        item_id = db.close_signout(
            self.app.conn, signout_id, self.app.current_user["id"], signed_in_at,
            condition_in, notes,
        )
        if send_to_maintenance:
            # A real service record, not just a status flip - otherwise the
            # weapon goes "in_maintenance" with nothing in service_records to
            # show for it, and never appears on the Maintenance screen.
            db.open_service_record(
                self.app.conn, item_id, self.app.current_user["id"],
                signed_in_at, maintenance_description, "",
            )

        self._reload()
        self.query_one("#signed_in_at", Input).value = db.now_str()
        self.query_one("#condition_in", Input).value = ""
        self.query_one("#notes", Input).value = ""
        self.query_one("#send_to_maintenance", Switch).value = False
        maintenance_description = self.query_one("#maintenance_description", Input)
        maintenance_description.value = ""
        maintenance_description.display = False

    def action_go_back(self) -> None:
        self.app.pop_screen()
