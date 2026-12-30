"""Weapon inventory screen: list, batch-add, edit, delete, view history."""

from __future__ import annotations

import re

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Static

from arms import db
from arms.button import Button
from arms.sortable import FilterInput, SortableDataTable

STATUS_LABELS = {
    "in_arms_room": "In Arms Room",
    "signed_out": "Signed Out",
    "in_maintenance": "In Maintenance",
}


def _increment_stock_number(stock_number: str, offset: int) -> str:
    """The first serial in a batch keeps the typed stock number as-is; each
    serial after it increments the trailing digits by one, preserving
    zero-padding (e.g. R005 -> R006, R007, ...)."""
    if offset == 0:
        return stock_number
    match = re.search(r"(\d+)$", stock_number)
    if not match:
        raise ValueError(f"'{stock_number}' has no trailing digits to increment")
    prefix = stock_number[: match.start()]
    digits = match.group(1)
    new_digits = str(int(digits) + offset).zfill(len(digits))
    return f"{prefix}{new_digits}"


class AddWeaponModal(ModalScreen[bool]):
    """Serials are comma-separated; nomenclature/notes apply to every serial.
    The stock number is the first in the sequence - later serials get it
    incremented (see _increment_stock_number)."""

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Weapon(s)", classes="stats")
            yield Input(placeholder="Stock number (first in sequence, e.g. R005)", id="stock_number")
            yield Input(placeholder="Serial number(s), comma-separated", id="serial")
            yield Input(placeholder="Nomenclature (e.g. M4 Carbine)", id="nomenclature")
            yield Input(placeholder="Notes (optional)", id="notes")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Add", variant="primary", id="add")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        stock_number = self.query_one("#stock_number", Input).value.strip()
        serials = [s.strip() for s in self.query_one("#serial", Input).value.split(",") if s.strip()]
        nomenclature = self.query_one("#nomenclature", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        error = self.query_one("#error", Label)

        if not stock_number:
            error.update("Stock number is required.")
            return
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

        try:
            stock_numbers = [_increment_stock_number(stock_number, i) for i in range(len(serials))]
        except ValueError as exc:
            error.update(f"Can't batch-add: {exc}")
            return

        for serial, sn in zip(serials, stock_numbers):
            db.create_weapon(self.app.conn, sn, serial, nomenclature, notes)
        self.dismiss(True)


class EditWeaponModal(ModalScreen[bool]):
    def __init__(self, weapon_row) -> None:
        super().__init__()
        self.weapon_row = weapon_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Edit Weapon - {self.weapon_row['serial_number']}", classes="stats")
            yield Input(value=self.weapon_row["stock_number"], placeholder="Stock number", id="stock_number")
            yield Input(value=self.weapon_row["serial_number"], placeholder="Serial number", id="serial")
            yield Input(value=self.weapon_row["nomenclature"], placeholder="Nomenclature", id="nomenclature")
            yield Input(value=self.weapon_row["notes"] or "", placeholder="Notes", id="notes")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Save", variant="primary", id="save")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        stock_number = self.query_one("#stock_number", Input).value.strip()
        serial = self.query_one("#serial", Input).value.strip()
        nomenclature = self.query_one("#nomenclature", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        error = self.query_one("#error", Label)

        if not stock_number or not serial or not nomenclature:
            error.update("Stock number, serial number, and nomenclature are required.")
            return
        if serial != self.weapon_row["serial_number"]:
            existing = db.get_weapon_by_serial(self.app.conn, serial)
            if existing is not None and existing["id"] != self.weapon_row["id"]:
                error.update(f"Serial '{serial}' is already used by another weapon.")
                return

        db.update_weapon(self.app.conn, self.weapon_row["id"], stock_number, serial, nomenclature, notes)
        self.dismiss(True)


class ConfirmDeleteModal(ModalScreen[bool]):
    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(self.message, classes="stats")
            with Horizontal(classes="actions"):
                yield Button("&Delete", variant="error", id="confirm")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")


class WeaponsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield FilterInput("weapons_table", "Filter by stock #, serial, or nomenclature...")
            yield SortableDataTable(id="weapons_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Add Weapon(s)", id="add", variant="primary")
                yield Button("&Edit Selected", id="edit")
                yield Button("&Delete Selected", id="delete", variant="error")
                yield Button("View &History", id="history")
                yield Button("&Back", id="back")
            yield Label("", id="error", classes="error")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#weapons_table", DataTable)
        table.add_columns("Stock #", "Serial", "Nomenclature", "Status", "Optic(s)", "Notes")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#weapons_table", SortableDataTable)
        rows = []
        for weapon in db.list_weapons(self.app.conn):
            optics = db.get_optics_for_item(self.app.conn, weapon["id"])
            optics_display = ", ".join(f"{o['optic_type']} {o['serial_number']}" for o in optics)
            cells = (
                weapon["stock_number"],
                weapon["serial_number"],
                weapon["nomenclature"],
                STATUS_LABELS.get(weapon["status"], weapon["status"]),
                optics_display,
                weapon["notes"] or "",
            )
            search = " ".join((weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"]))
            rows.append((cells, str(weapon["id"]), search))
        table.load_rows(rows)

    def _selected_weapon(self):
        table = self.query_one("#weapons_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_weapon(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        error = self.query_one("#error", Label)
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddWeaponModal(), self._on_modal_result)
        elif event.button.id == "edit":
            weapon = self._selected_weapon()
            if weapon is not None:
                self.app.push_screen(EditWeaponModal(weapon), self._on_modal_result)
        elif event.button.id == "delete":
            weapon = self._selected_weapon()
            if weapon is None:
                return
            if db.weapon_has_history(self.app.conn, weapon["id"]):
                error.update(
                    f"Can't delete {weapon['serial_number']} - it has sign-out or maintenance history."
                )
                return
            if db.weapon_has_cards(self.app.conn, weapon["id"]):
                error.update(f"Can't delete {weapon['serial_number']} - turn in its weapons cards first.")
                return
            error.update("")
            self.app.push_screen(
                ConfirmDeleteModal(f"Delete weapon {weapon['serial_number']}? This cannot be undone."),
                lambda confirmed: self._on_delete_confirmed(confirmed, weapon["id"]),
            )
        elif event.button.id == "history":
            weapon = self._selected_weapon()
            if weapon is not None:
                from arms.screens.history import HistoryScreen

                self.app.push_screen(HistoryScreen(weapon["id"]))

    def _on_delete_confirmed(self, confirmed: bool, weapon_id: int) -> None:
        if confirmed:
            # Again, as ARMS on another account may have signed it out meanwhile.
            if db.weapon_has_history(self.app.conn, weapon_id):
                self.query_one("#error", Label).update("Not deleted - it has history by now.")
            elif db.weapon_has_cards(self.app.conn, weapon_id):
                self.query_one("#error", Label).update("Not deleted - a weapons card is out for it by now.")
            else:
                db.delete_weapon(self.app.conn, weapon_id)
            self._reload()

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
