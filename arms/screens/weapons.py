"""Weapon inventory screen: list, batch-add, edit, view history."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static

from arms import db

STATUS_LABELS = {
    "in_arms_room": "In Arms Room",
    "signed_out": "Signed Out",
    "in_maintenance": "In Maintenance",
}


class AddWeaponModal(ModalScreen[bool]):
    """Serials are comma-separated; nomenclature/notes apply to every serial."""

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Weapon(s)", classes="stats")
            yield Input(placeholder="Serial number(s), comma-separated", id="serial")
            yield Input(placeholder="Nomenclature (e.g. M4 Carbine)", id="nomenclature")
            yield Input(placeholder="Notes (optional)", id="notes")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Add", variant="primary", id="add")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        serials = [s.strip() for s in self.query_one("#serial", Input).value.split(",") if s.strip()]
        nomenclature = self.query_one("#nomenclature", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        error = self.query_one("#error", Label)

        if not serials:
            error.update("At least one serial number is required.")
            return
        if not nomenclature:
            error.update("Nomenclature is required.")
            return
        if len(set(serials)) != len(serials):
            error.update("Duplicate serial numbers in the list.")
            return
        existing = [s for s in serials if db.get_weapon_by_serial(self.app.conn, s) is not None]
        if existing:
            error.update(f"Already exists: {', '.join(existing)}")
            return

        for serial in serials:
            db.create_weapon(self.app.conn, serial, nomenclature, notes)
        self.dismiss(True)


class EditWeaponModal(ModalScreen[bool]):
    def __init__(self, weapon_row) -> None:
        super().__init__()
        self.weapon_row = weapon_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Edit Weapon - Serial {self.weapon_row['serial_number']}", classes="stats")
            yield Input(value=self.weapon_row["nomenclature"], placeholder="Nomenclature", id="nomenclature")
            yield Input(value=self.weapon_row["notes"] or "", placeholder="Notes", id="notes")
            with Horizontal(classes="actions"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        nomenclature = self.query_one("#nomenclature", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        db.update_weapon(self.app.conn, self.weapon_row["id"], nomenclature, notes)
        self.dismiss(True)


class WeaponsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield DataTable(id="weapons_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Add Weapon(s)", id="add", variant="primary")
                yield Button("Edit Selected", id="edit")
                yield Button("View History", id="history")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#weapons_table", DataTable)
        table.add_columns("ID", "Serial", "Nomenclature", "Status", "Optic(s)", "Notes")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#weapons_table", DataTable)
        table.clear()
        for weapon in db.list_weapons(self.app.conn):
            optics = db.get_optics_for_item(self.app.conn, weapon["id"])
            optics_display = ", ".join(f"{o['optic_type']} {o['serial_number']}" for o in optics)
            table.add_row(
                str(weapon["id"]),
                weapon["serial_number"],
                weapon["nomenclature"],
                STATUS_LABELS.get(weapon["status"], weapon["status"]),
                optics_display,
                weapon["notes"] or "",
                key=str(weapon["id"]),
            )

    def _selected_weapon(self):
        table = self.query_one("#weapons_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_weapon(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddWeaponModal(), self._on_modal_result)
        elif event.button.id == "edit":
            weapon = self._selected_weapon()
            if weapon is not None:
                self.app.push_screen(EditWeaponModal(weapon), self._on_modal_result)
        elif event.button.id == "history":
            weapon = self._selected_weapon()
            if weapon is not None:
                from arms.screens.history import HistoryScreen

                self.app.push_screen(HistoryScreen(weapon["id"]))

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
