"""Sign-in screen: return one or more signed-out weapons."""

from __future__ import annotations

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, Label, Static, Switch

from arms import db
from arms.button import Button
from arms.screens.personnel import format_personnel_display
from arms.selectable import CheckableDataTable, show_count
from arms.sortable import FilterInput
from arms.toggle import TextSwitch


class SignInScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Highlight a signed-out weapon, or select several with Space, then record the "
                "return. Type 'overdue' to list only late ones.",
                classes="stats",
            )
            yield FilterInput("signouts_table", "Filter by stock #, serial, optic, or personnel name...")
            yield CheckableDataTable(id="signouts_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Input(placeholder="Signed in on (YYYY-MM-DD)", id="signed_in_at")
                yield Input(placeholder="Condition at sign-in", id="condition_in")
                yield Input(placeholder="Notes (optional)", id="notes")
                with Horizontal(classes="field-row"):
                    yield Label("Send to maintenance:")
                    yield TextSwitch(id="send_to_maintenance")
                yield Input(
                    placeholder="Maintenance issue (required if sending to maintenance)",
                    id="maintenance_description",
                )
                yield Label("", id="error", classes="error")
                with Horizontal(classes="actions"):
                    yield Button("&Sign In", id="signin", variant="primary")
                    yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#signouts_table", CheckableDataTable)
        table.add_columns("Sel", "Stock #", "Serial", "Due", "Nomenclature", "Personnel", "Optic", "Signed Out At")
        self.query_one("#signed_in_at", Input).value = db.now_str()
        # Hidden (not just disabled) until "Send to maintenance" is checked -
        # it's only ever relevant then, and the form is tall enough already
        # without carrying its height in the common case where it isn't used.
        self.query_one("#maintenance_description", Input).display = False
        self._reload()
        # Space and Shift+ only select while the table has focus.
        table.focus()

    def on_screen_resume(self) -> None:
        self._reload()
        self.query_one("#signouts_table", CheckableDataTable).focus()

    def _reload(self) -> None:
        table = self.query_one("#signouts_table", CheckableDataTable)
        rows = []
        for s in db.list_open_signouts(self.app.conn):
            personnel_display = format_personnel_display(
                s["personnel_name"], s["personnel_rank"] or "", s["personnel_section"] or ""
            )
            # escape(): older sign-outs may have free text here, not a date.
            due = escape(s["expected_return_at"] or "")
            if db.is_overdue(s["expected_return_at"]):
                due += " OVERDUE"
            optics = db.describe_signout_optics(s["optics"])
            cells = (
                "", s["stock_number"], s["serial_number"], due, s["nomenclature"],
                personnel_display, escape(optics), s["signed_out_at"],
            )
            search = " ".join((s["stock_number"], s["serial_number"], s["nomenclature"], personnel_display, due, optics))
            rows.append((cells, str(s["id"]), search))
        table.load_rows(rows)

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        show_count(self.query_one("#signin", Button), "&Sign In", len(event.data_table.checked))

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
        signout_ids = self.query_one("#signouts_table", CheckableDataTable).selected_ids()
        error = self.query_one("#error", Label)
        if not signout_ids:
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

        # Batch = one close_signout() per selected row with the shared form
        # values, same UI-layer loop convention as the Maintenance modals.
        optics = []
        count = 0
        for signout_id in signout_ids:
            try:
                item_id = db.close_signout(
                    self.app.conn, signout_id, self.app.current_user["id"], signed_in_at,
                    condition_in, notes,
                )
            except db.OutdatedError:
                continue  # signed in meanwhile, by ARMS on another account
            count += 1
            recorded = db.get_signout(self.app.conn, signout_id)["optics"]
            if recorded is not None:
                optics.append(db.describe_signout_optics(recorded))
            if send_to_maintenance:
                # A real service record, not just a status flip - otherwise the
                # weapon goes "in_maintenance" with nothing in service_records to
                # show for it, and never appears on the Maintenance screen.
                db.open_service_record(
                    self.app.conn, item_id, self.app.current_user["id"],
                    signed_in_at, maintenance_description, "",
                )

        if count < len(signout_ids):
            self.app.notify(
                f"Already signed in by someone else, so left as is: {len(signout_ids) - count}.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        message = f"Signed in {count} weapon{'s' if count != 1 else ''}."
        if any(optics):
            message += f" Check for: {', '.join(filter(None, optics))}."
        if count:
            self.app.notify(message, timeout=10 if any(optics) else None, markup=False)
        error.update("")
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
