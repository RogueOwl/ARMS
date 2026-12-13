"""Optics screen: list optics by type/serial, assign/unassign to a weapon."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from arms import db, sortable


class AddOpticModal(ModalScreen[bool]):
    """Serials are comma-separated; type/notes apply to every serial."""

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Optic(s)", classes="stats")
            yield Input(placeholder="Serial number(s), comma-separated", id="serial")
            yield Input(placeholder="Type (e.g. ACOG, Aimpoint)", id="optic_type")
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
        optic_type = self.query_one("#optic_type", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        error = self.query_one("#error", Label)

        if not serials:
            error.update("At least one serial number is required.")
            return
        if not optic_type:
            error.update("Type is required.")
            return
        if len(set(serials)) != len(serials):
            error.update("Duplicate serial numbers in the list.")
            return
        existing = [s for s in serials if db.get_optic_by_serial(self.app.conn, s) is not None]
        if existing:
            error.update(f"Already exists: {', '.join(existing)}")
            return

        for serial in serials:
            db.create_optic(self.app.conn, serial, optic_type, notes)
        self.dismiss(True)


class AssignOpticModal(ModalScreen[bool]):
    def __init__(self, optic_row) -> None:
        super().__init__()
        self.optic_row = optic_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Assign Optic - {self.optic_row['serial_number']}", classes="stats")
            yield Select([], id="item", prompt="Select weapon")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Assign", variant="primary", id="assign")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        select = self.query_one("#item", Select)
        options = [
            (f"{weapon['serial_number']} - {weapon['nomenclature']}", weapon["id"])
            for weapon in db.list_weapons(self.app.conn)
        ]
        select.set_options(options)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        item_id = self.query_one("#item", Select).value
        error = self.query_one("#error", Label)
        if item_id is None or item_id == Select.BLANK:
            error.update("Select a weapon.")
            return
        db.assign_optic(self.app.conn, self.optic_row["id"], item_id)
        self.dismiss(True)


class OpticsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield DataTable(id="optics_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Add Optic", id="add", variant="primary")
                yield Button("Assign to Weapon", id="assign")
                yield Button("Unassign", id="unassign")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#optics_table", DataTable)
        table.add_columns("ID", "Serial", "Type", "Assigned To", "Notes")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#optics_table", DataTable)
        table.clear()
        for o in db.list_optics(self.app.conn):
            assigned_to = (
                f"{o['item_serial']} - {o['item_nomenclature']}" if o["assigned_item_id"] else ""
            )
            table.add_row(
                str(o["id"]), o["serial_number"], o["optic_type"], assigned_to,
                o["notes"] or "", key=str(o["id"]),
            )
        sortable.reset_sort_state(table)

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        sortable.handle_header_selected(event)

    def _selected_optic(self):
        table = self.query_one("#optics_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_optic(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddOpticModal(), self._on_modal_result)
        elif event.button.id == "assign":
            optic = self._selected_optic()
            if optic is not None:
                self.app.push_screen(AssignOpticModal(optic), self._on_modal_result)
        elif event.button.id == "unassign":
            optic = self._selected_optic()
            if optic is not None:
                db.unassign_optic(self.app.conn, optic["id"])
                self._reload()

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
