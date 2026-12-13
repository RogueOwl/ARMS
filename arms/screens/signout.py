"""Sign-out screen: sign a weapon out to a person."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from arms import db
from arms.screens.personnel import format_personnel_display, parse_rank_and_name


class QuickPersonnelModal(ModalScreen[int | None]):
    """Type rank and name together (e.g. 'CPT Smith') to add someone not yet
    in the roster and sign the weapon out to them in one action. Creates the
    personnel record here and returns its id; SignOutScreen does the actual
    sign-out right after using whatever's already in the main form's fields
    (date/condition/notes) - that's what makes it "one action" from the
    person using it, without this modal needing its own copies of those
    fields. Section is left blank, same as AddPersonnelModal's quick-add -
    fill it in later from the Personnel screen."""

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("New personnel - type rank and name, e.g. 'CPT Smith'", classes="stats")
            yield Input(placeholder="Rank Name", id="rank_name")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Sign Out", variant="primary", id="add")
                yield Button("Cancel", id="cancel")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        self._submit()

    def _submit(self) -> None:
        text = self.query_one("#rank_name", Input).value.strip()
        error = self.query_one("#error", Label)
        if not text:
            error.update("Type a name (rank optional), e.g. 'CPT Smith'.")
            return
        rank, full_name = parse_rank_and_name(text)
        personnel_id = db.create_personnel(self.app.conn, full_name, rank, "")
        self.dismiss(personnel_id)


class SignOutScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Select a weapon below, then fill in the sign-out details.", classes="stats")
            yield DataTable(id="weapons_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Select([], id="personnel", prompt="Select personnel")
                yield Button("New Personnel...", id="new_personnel")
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
        elif event.button.id == "new_personnel":
            if self._selected_weapon() is None:
                self.query_one("#error", Label).update("Select a weapon to sign out.")
                return
            self.app.push_screen(QuickPersonnelModal(), self._on_quick_personnel)
        elif event.button.id == "signout":
            self._do_signout()

    def _on_quick_personnel(self, personnel_id: int | None) -> None:
        if personnel_id is None:
            return
        self._reload_personnel()
        self._signout_to(personnel_id)

    def _do_signout(self) -> None:
        personnel_id = self.query_one("#personnel", Select).value
        if personnel_id is None or personnel_id == Select.BLANK:
            self.query_one("#error", Label).update("Select personnel.")
            return
        self._signout_to(personnel_id)

    def _signout_to(self, personnel_id: int) -> None:
        error = self.query_one("#error", Label)
        weapon = self._selected_weapon()

        if weapon is None:
            error.update("Select a weapon to sign out.")
            return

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
