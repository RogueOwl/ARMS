"""Item inventory screen: list, add, edit, view history."""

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


class AddItemModal(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Item", classes="stats")
            yield Input(placeholder="Serial number", id="serial")
            yield Input(placeholder="Nomenclature (e.g. M4 Carbine)", id="nomenclature")
            yield Input(placeholder="Category (e.g. weapon, optic, radio)", id="category")
            yield Input(placeholder="Notes (optional)", id="notes")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Add", variant="primary", id="add")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        serial = self.query_one("#serial", Input).value.strip()
        nomenclature = self.query_one("#nomenclature", Input).value.strip()
        category = self.query_one("#category", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        error = self.query_one("#error", Label)

        if not serial or not nomenclature:
            error.update("Serial number and nomenclature are required.")
            return
        if db.get_item_by_serial(self.app.conn, serial) is not None:
            error.update(f"Serial '{serial}' already exists.")
            return

        db.create_item(self.app.conn, serial, nomenclature, category, notes)
        self.dismiss(True)


class EditItemModal(ModalScreen[bool]):
    def __init__(self, item_row) -> None:
        super().__init__()
        self.item_row = item_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Edit Item - Serial {self.item_row['serial_number']}", classes="stats")
            yield Input(value=self.item_row["nomenclature"], placeholder="Nomenclature", id="nomenclature")
            yield Input(value=self.item_row["category"] or "", placeholder="Category", id="category")
            yield Input(value=self.item_row["notes"] or "", placeholder="Notes", id="notes")
            with Horizontal(classes="actions"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        nomenclature = self.query_one("#nomenclature", Input).value.strip()
        category = self.query_one("#category", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        db.update_item(self.app.conn, self.item_row["id"], nomenclature, category, notes)
        self.dismiss(True)


class ItemsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield DataTable(id="items_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Add Item", id="add", variant="primary")
                yield Button("Edit Selected", id="edit")
                yield Button("View History", id="history")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#items_table", DataTable)
        table.add_columns("ID", "Serial", "Nomenclature", "Category", "Status", "Optic(s)", "Notes")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#items_table", DataTable)
        table.clear()
        for item in db.list_items(self.app.conn):
            optics = db.get_optics_for_item(self.app.conn, item["id"])
            optics_display = ", ".join(f"{o['optic_type']} {o['serial_number']}" for o in optics)
            table.add_row(
                str(item["id"]),
                item["serial_number"],
                item["nomenclature"],
                item["category"] or "",
                STATUS_LABELS.get(item["status"], item["status"]),
                optics_display,
                item["notes"] or "",
                key=str(item["id"]),
            )

    def _selected_item(self):
        table = self.query_one("#items_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_item(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddItemModal(), self._on_modal_result)
        elif event.button.id == "edit":
            item = self._selected_item()
            if item is not None:
                self.app.push_screen(EditItemModal(item), self._on_modal_result)
        elif event.button.id == "history":
            item = self._selected_item()
            if item is not None:
                from arms.screens.history import HistoryScreen

                self.app.push_screen(HistoryScreen(item["id"]))

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
