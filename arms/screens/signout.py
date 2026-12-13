"""Sign-out screen: sign a weapon out to a person."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from arms import db
from arms.screens.personnel import format_personnel_display, parse_rank_and_name


class SignOutScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Select a weapon below, then fill in the sign-out details.", classes="stats")
            yield DataTable(id="weapons_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Select([], id="personnel", prompt="Select personnel")
                yield Input(placeholder="New Personnel... (e.g. CPT Smith)", id="new_personnel")
                yield Input(placeholder="Signed out on (YYYY-MM-DD)", id="signed_out_at")
                yield Input(placeholder="Expected return (optional, e.g. 2026-12-19)", id="expected_return")
                yield Input(placeholder="Condition at sign-out (e.g. serviceable)", id="condition_out")
                yield Input(placeholder="Notes (optional)", id="notes")
                yield Label("", id="error", classes="error")
                with Horizontal(classes="actions"):
                    yield Button("Sign Out", id="signout", variant="primary")
                    yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#weapons_table", DataTable)
        table.add_columns("Stock #", "Serial", "Nomenclature")
        self.query_one("#signed_out_at", Input).value = db.now_str()
        self._reload_weapons()
        self._reload_personnel()

    def on_screen_resume(self) -> None:
        self._reload_weapons()
        self._reload_personnel()

    def _reload_weapons(self) -> None:
        table = self.query_one("#weapons_table", DataTable)
        table.clear()
        for weapon in db.list_weapons(self.app.conn, status="in_arms_room"):
            table.add_row(
                weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"],
                key=str(weapon["id"]),
            )

    def _reload_personnel(self) -> None:
        select = self.query_one("#personnel", Select)
        options = [
            (format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or ""), p["id"])
            for p in db.list_personnel(self.app.conn)
        ]
        select.set_options(options)

    def _selected_weapon(self):
        table = self.query_one("#weapons_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_weapon(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "signout":
            self._do_signout()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "new_personnel":
            self._do_signout()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "personnel":
            return
        new_personnel = self.query_one("#new_personnel", Input)
        # Select.BLANK (a leftover legacy sentinel equal to False) only
        # covers the pristine never-touched state - after an explicit
        # .clear() (or picking the blank prompt again) the value becomes
        # Select.NULL instead, which doesn't equal BLANK. is_blank checks
        # against NULL and is the one reliable way to ask "nothing picked".
        picked_existing = not event.select.is_blank()
        new_personnel.disabled = picked_existing
        if picked_existing:
            # Locked, not just visually disabled - clear it so stale text
            # can't end up used if the dropdown gets reset back to blank
            # later without the field being re-typed.
            new_personnel.value = ""

    def _do_signout(self) -> None:
        error = self.query_one("#error", Label)
        weapon = self._selected_weapon()
        if weapon is None:
            error.update("Select a weapon to sign out.")
            return

        # Validate weapon selection before creating anything - otherwise a
        # sign-out that fails this check would still leave behind a newly
        # created personnel record with no sign-out to show for it.
        new_personnel_text = self.query_one("#new_personnel", Input).value.strip()
        if new_personnel_text:
            rank, full_name = parse_rank_and_name(new_personnel_text)
            personnel_id = db.create_personnel(self.app.conn, full_name, rank, "")
        else:
            select = self.query_one("#personnel", Select)
            if select.is_blank():
                error.update("Select personnel, or type a name under New Personnel...")
                return
            personnel_id = select.value

        signed_out_at = self.query_one("#signed_out_at", Input).value.strip() or db.now_str()
        expected_return = self.query_one("#expected_return", Input).value.strip() or None
        condition_out = self.query_one("#condition_out", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()

        db.open_signout(
            self.app.conn, weapon["id"], personnel_id, self.app.current_user["id"], signed_out_at,
            expected_return, condition_out, notes,
        )
        self.app.pop_screen()

    def action_go_back(self) -> None:
        self.app.pop_screen()
