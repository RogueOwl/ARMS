"""Maintenance screen: send weapons to service, and return them to service."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static

from arms import db


class OpenServiceModal(ModalScreen[bool]):
    def __init__(self, weapon_row) -> None:
        super().__init__()
        self.weapon_row = weapon_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Send to Maintenance - {self.weapon_row['serial_number']}", classes="stats")
            yield Input(placeholder="Opened on (YYYY-MM-DD)", id="opened_at")
            yield Input(placeholder="Description of issue", id="description")
            yield Input(placeholder="Performed by (shop/technician, optional)", id="performed_by")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Send", variant="primary", id="send")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#opened_at", Input).value = db.now_str()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        opened_at = self.query_one("#opened_at", Input).value.strip() or db.now_str()
        description = self.query_one("#description", Input).value.strip()
        performed_by = self.query_one("#performed_by", Input).value.strip()
        if not description:
            self.query_one("#error", Label).update("Description is required.")
            return
        db.open_service_record(
            self.app.conn, self.weapon_row["id"], self.app.current_user["id"],
            opened_at, description, performed_by,
        )
        self.dismiss(True)


class CloseServiceModal(ModalScreen[bool]):
    def __init__(self, record_row) -> None:
        super().__init__()
        self.record_row = record_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Return to Service - {self.record_row['serial_number']}", classes="stats")
            yield Input(placeholder="Closed on (YYYY-MM-DD)", id="closed_at")
            yield Input(placeholder="Resolution notes", id="resolution")
            with Horizontal(classes="actions"):
                yield Button("Return to Service", variant="primary", id="close")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#closed_at", Input).value = db.now_str()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        closed_at = self.query_one("#closed_at", Input).value.strip() or db.now_str()
        resolution = self.query_one("#resolution", Input).value.strip()
        db.close_service_record(
            self.app.conn, self.record_row["id"], self.app.current_user["id"], closed_at, resolution
        )
        self.dismiss(True)


class MaintenanceScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Weapons in arms room (select to send to maintenance):", classes="stats")
            yield DataTable(id="weapons_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Send to Maintenance", id="send", variant="primary")

            yield Static("Open service records (select to return to service):", classes="stats")
            yield DataTable(id="service_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Return to Service", id="return", variant="primary")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#weapons_table", DataTable).add_columns("Stock #", "Serial", "Nomenclature")
        self.query_one("#service_table", DataTable).add_columns(
            "Stock #", "Serial", "Nomenclature", "Opened At", "Description", "Performed By"
        )
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        weapons_table = self.query_one("#weapons_table", DataTable)
        weapons_table.clear()
        for weapon in db.list_weapons(self.app.conn, status="in_arms_room"):
            weapons_table.add_row(
                weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"],
                key=str(weapon["id"]),
            )

        service_table = self.query_one("#service_table", DataTable)
        service_table.clear()
        for rec in db.list_open_service_records(self.app.conn):
            service_table.add_row(
                rec["stock_number"], rec["serial_number"], rec["nomenclature"],
                rec["opened_at"], rec["description"], rec["performed_by"] or "",
                key=str(rec["id"]),
            )

    def _selected_row_id(self, table_id: str) -> int | None:
        table = self.query_one(table_id, DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return int(row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "send":
            weapon_id = self._selected_row_id("#weapons_table")
            if weapon_id is not None:
                weapon = db.get_weapon(self.app.conn, weapon_id)
                self.app.push_screen(OpenServiceModal(weapon), self._on_modal_result)
        elif event.button.id == "return":
            record_id = self._selected_row_id("#service_table")
            if record_id is not None:
                record = next(
                    r for r in db.list_open_service_records(self.app.conn) if r["id"] == record_id
                )
                self.app.push_screen(CloseServiceModal(record), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
