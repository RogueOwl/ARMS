"""Maintenance screen: send items to service, and return them to service."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static

from arms import db


class OpenServiceModal(ModalScreen[bool]):
    def __init__(self, item_row) -> None:
        super().__init__()
        self.item_row = item_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Send to Maintenance - {self.item_row['serial_number']}", classes="stats")
            yield Input(placeholder="Description of issue", id="description")
            yield Input(placeholder="Performed by (shop/technician, optional)", id="performed_by")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Send", variant="primary", id="send")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        description = self.query_one("#description", Input).value.strip()
        performed_by = self.query_one("#performed_by", Input).value.strip()
        if not description:
            self.query_one("#error", Label).update("Description is required.")
            return
        db.open_service_record(
            self.app.conn, self.item_row["id"], self.app.current_user["id"], description, performed_by
        )
        self.dismiss(True)


class CloseServiceModal(ModalScreen[bool]):
    def __init__(self, record_row) -> None:
        super().__init__()
        self.record_row = record_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Return to Service - {self.record_row['serial_number']}", classes="stats")
            yield Input(placeholder="Resolution notes", id="resolution")
            with Horizontal(classes="actions"):
                yield Button("Return to Service", variant="primary", id="close")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        resolution = self.query_one("#resolution", Input).value.strip()
        db.close_service_record(self.app.conn, self.record_row["id"], self.app.current_user["id"], resolution)
        self.dismiss(True)


class MaintenanceScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Items in arms room (select to send to maintenance):", classes="stats")
            yield DataTable(id="items_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Send to Maintenance", id="send", variant="primary")

            yield Static("Open service records (select to return to service):", classes="stats")
            yield DataTable(id="service_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Return to Service", id="return", variant="primary")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#items_table", DataTable).add_columns("ID", "Serial", "Nomenclature", "Category")
        self.query_one("#service_table", DataTable).add_columns(
            "ID", "Serial", "Nomenclature", "Opened At", "Description", "Performed By"
        )
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        items_table = self.query_one("#items_table", DataTable)
        items_table.clear()
        for item in db.list_items(self.app.conn, status="in_arms_room"):
            items_table.add_row(
                str(item["id"]), item["serial_number"], item["nomenclature"],
                item["category"] or "", key=str(item["id"]),
            )

        service_table = self.query_one("#service_table", DataTable)
        service_table.clear()
        for rec in db.list_open_service_records(self.app.conn):
            service_table.add_row(
                str(rec["id"]), rec["serial_number"], rec["nomenclature"],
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
            item_id = self._selected_row_id("#items_table")
            if item_id is not None:
                item = db.get_item(self.app.conn, item_id)
                self.app.push_screen(OpenServiceModal(item), self._on_modal_result)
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
