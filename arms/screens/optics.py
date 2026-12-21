"""Optics screen: list optics by type/serial, add, edit, delete, assign/unassign to a weapon,
view history."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Select, Static

from arms import db
from arms.button import Button
from arms.screens.history import OpticHistoryScreen
from arms.screens.weapons import ConfirmDeleteModal
from arms.sortable import FilterInput, SortableDataTable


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
                yield Button("&Add", variant="primary", id="add")
                yield Button("&Cancel", id="cancel")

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


class EditOpticModal(ModalScreen[bool]):
    def __init__(self, optic_row) -> None:
        super().__init__()
        self.optic_row = optic_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Edit Optic - {self.optic_row['serial_number']}", classes="stats")
            yield Input(value=self.optic_row["serial_number"], placeholder="Serial number", id="serial")
            yield Input(value=self.optic_row["optic_type"], placeholder="Type", id="optic_type")
            yield Input(value=self.optic_row["notes"] or "", placeholder="Notes", id="notes")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Save", variant="primary", id="save")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        serial = self.query_one("#serial", Input).value.strip()
        optic_type = self.query_one("#optic_type", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()
        error = self.query_one("#error", Label)

        if not serial or not optic_type:
            error.update("Serial number and type are required.")
            return
        if serial != self.optic_row["serial_number"]:
            existing = db.get_optic_by_serial(self.app.conn, serial)
            if existing is not None and existing["id"] != self.optic_row["id"]:
                error.update(f"Serial '{serial}' is already used by another optic.")
                return

        db.update_optic(self.app.conn, self.optic_row["id"], serial, optic_type, notes)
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
                yield Button("&Assign", variant="primary", id="assign")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        select = self.query_one("#item", Select)
        # One optic per weapon: hide weapons that already have a different
        # optic assigned. This optic's own current weapon stays listed.
        taken = {
            optic["assigned_item_id"]
            for optic in db.list_optics(self.app.conn)
            if optic["assigned_item_id"] is not None and optic["id"] != self.optic_row["id"]
        }
        options = [
            (f"{weapon['serial_number']} - {weapon['nomenclature']}", weapon["id"])
            for weapon in db.list_weapons(self.app.conn)
            if weapon["id"] not in taken
        ]
        select.set_options(options)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        select = self.query_one("#item", Select)
        # is_blank(), not `== Select.BLANK`: an empty Select holds
        # Select.NULL, which doesn't equal BLANK (see CLAUDE.md).
        if select.is_blank():
            self.query_one("#error", Label).update("Select a weapon.")
            return
        db.assign_optic(self.app.conn, self.optic_row["id"], select.value)
        self.dismiss(True)


class OpticsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield FilterInput("optics_table", "Filter by serial, type, or assigned weapon serial...")
            yield SortableDataTable(id="optics_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Add Optic", id="add", variant="primary")
                yield Button("&Edit Selected", id="edit")
                yield Button("&Delete Selected", id="delete", variant="error")
            # Two rows: seven buttons don't fit across an 80-column terminal.
            with Horizontal(classes="actions compact"):
                yield Button("Assign to &Weapon", id="assign")
                yield Button("&Unassign", id="unassign")
                yield Button("View &History", id="history")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#optics_table", DataTable)
        table.add_columns("ID", "Serial", "Type", "Assigned To", "Notes")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#optics_table", SortableDataTable)
        rows = []
        for o in db.list_optics(self.app.conn):
            assigned_to = (
                f"{o['item_serial']} - {o['item_nomenclature']}" if o["assigned_item_id"] else ""
            )
            cells = (str(o["id"]), o["serial_number"], o["optic_type"], assigned_to, o["notes"] or "")
            search = " ".join((o["serial_number"], o["optic_type"], o["item_serial"] or ""))
            rows.append((cells, str(o["id"]), search))
        table.load_rows(rows)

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
        elif event.button.id == "edit":
            optic = self._selected_optic()
            if optic is not None:
                self.app.push_screen(EditOpticModal(optic), self._on_modal_result)
        elif event.button.id == "delete":
            optic = self._selected_optic()
            if optic is None:
                return
            self.app.push_screen(
                ConfirmDeleteModal(f"Delete optic {optic['serial_number']}? This cannot be undone."),
                lambda confirmed: self._on_delete_confirmed(confirmed, optic["id"]),
            )
        elif event.button.id == "assign":
            optic = self._selected_optic()
            if optic is not None:
                self.app.push_screen(AssignOpticModal(optic), self._on_modal_result)
        elif event.button.id == "history":
            optic = self._selected_optic()
            if optic is not None:
                self.app.push_screen(OpticHistoryScreen(optic["id"]))
        elif event.button.id == "unassign":
            optic = self._selected_optic()
            if optic is not None:
                db.unassign_optic(self.app.conn, optic["id"])
                self._reload()

    def _on_delete_confirmed(self, confirmed: bool, optic_id: int) -> None:
        if confirmed:
            db.delete_optic(self.app.conn, optic_id)
            self._reload()

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
