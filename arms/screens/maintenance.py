"""Maintenance screen: send weapons to service, and return them to service."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Input, Label, Static

from arms import db
from arms.button import Button
from arms.selectable import CheckableDataTable, show_count
from arms.sortable import FilterInput


class OpenServiceModal(ModalScreen[bool]):
    """Takes a list of weapons so a batch (e.g. a regular service run) can be
    sent to maintenance together with one shared description/performed-by."""

    def __init__(self, weapon_rows: list) -> None:
        super().__init__()
        self.weapon_rows = weapon_rows

    def compose(self) -> ComposeResult:
        if len(self.weapon_rows) == 1:
            title = f"Send to Maintenance - {self.weapon_rows[0]['serial_number']}"
        else:
            serials = ", ".join(w["serial_number"] for w in self.weapon_rows)
            title = f"Send {len(self.weapon_rows)} Weapons to Maintenance - {serials}"
        with Vertical(classes="form-box"):
            yield Static(title, classes="stats")
            yield Input(placeholder="Opened on (YYYY-MM-DD)", id="opened_at")
            yield Input(placeholder="Description of issue", id="description")
            yield Input(placeholder="Performed by (shop/technician, optional)", id="performed_by")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Send", variant="primary", id="send")
                yield Button("&Cancel", id="cancel")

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
        outdated = 0
        for weapon_row in self.weapon_rows:
            try:
                db.open_service_record(
                    self.app.conn, weapon_row["id"], self.app.current_user["id"],
                    opened_at, description, performed_by,
                )
            except db.OutdatedError:
                outdated += 1
        if outdated:
            self.app.notify(
                f"No longer in the arms room, so not sent to maintenance: {outdated}.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        self.dismiss(True)


class CloseServiceModal(ModalScreen[bool]):
    """Takes a list of service records so a batch can be returned to
    service together with one shared resolution, same convention as
    OpenServiceModal."""

    def __init__(self, record_rows: list) -> None:
        super().__init__()
        self.record_rows = record_rows

    def compose(self) -> ComposeResult:
        if len(self.record_rows) == 1:
            title = f"Return to Service - {self.record_rows[0]['serial_number']}"
        else:
            serials = ", ".join(r["serial_number"] for r in self.record_rows)
            title = f"Return {len(self.record_rows)} Weapons to Service - {serials}"
        with Vertical(classes="form-box"):
            yield Static(title, classes="stats")
            yield Input(placeholder="Closed on (YYYY-MM-DD)", id="closed_at")
            yield Input(placeholder="Resolution notes", id="resolution")
            with Horizontal(classes="actions"):
                yield Button("&Return to Service", variant="primary", id="close")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#closed_at", Input).value = db.now_str()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        closed_at = self.query_one("#closed_at", Input).value.strip() or db.now_str()
        resolution = self.query_one("#resolution", Input).value.strip()
        outdated = 0
        for record_row in self.record_rows:
            try:
                db.close_service_record(
                    self.app.conn, record_row["id"], self.app.current_user["id"], closed_at, resolution
                )
            except db.OutdatedError:
                outdated += 1
        if outdated:
            self.app.notify(
                f"Already returned to service by someone else, so left as is: {outdated}.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        self.dismiss(True)


class MaintenanceScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self) -> None:
        super().__init__()
        self._weapons_in_room: list = []
        self._open_service_records: list = []

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Weapons in arms room (Space selects several, to send together):",
                classes="stats",
            )
            yield FilterInput("weapons_table", "Filter by stock #, serial, or nomenclature...")
            yield CheckableDataTable(id="weapons_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Send to Maintenance", id="send", variant="primary")

            yield Static(
                "Open service records (Space selects several, to return together):",
                classes="stats",
            )
            yield FilterInput("service_table", "Filter by stock #, serial, or nomenclature...")
            yield CheckableDataTable(id="service_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Return to Service", id="return", variant="primary")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#weapons_table", CheckableDataTable).add_columns(
            "Sel", "Stock #", "Serial", "Nomenclature", "Last Maintenance"
        )
        self.query_one("#service_table", CheckableDataTable).add_columns(
            "Sel", "Stock #", "Serial", "Nomenclature", "Opened At", "Description", "Performed By"
        )
        self._reload()
        # Space and Shift+ only select while the table has focus.
        self.query_one("#weapons_table", CheckableDataTable).focus()

    def on_screen_resume(self) -> None:
        self._reload()
        self.query_one("#weapons_table", CheckableDataTable).focus()

    def _reload(self) -> None:
        self._weapons_in_room = db.list_weapons_with_last_activity(
            self.app.conn, status="in_arms_room"
        )
        self._weapons_in_room_by_id = {w["id"]: w for w in self._weapons_in_room}
        table = self.query_one("#weapons_table", CheckableDataTable)
        table.load_rows(
            (
                (
                    "", weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"],
                    # Date only - legacy rows may still carry a time component.
                    (weapon["last_service_at"] or "")[:10],
                ),
                str(weapon["id"]),
                " ".join((weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"])),
            )
            for weapon in self._weapons_in_room
        )

        self._open_service_records = db.list_open_service_records(self.app.conn)
        self._open_service_records_by_id = {r["id"]: r for r in self._open_service_records}
        service_table = self.query_one("#service_table", CheckableDataTable)
        service_table.load_rows(
            (
                (
                    "", rec["stock_number"], rec["serial_number"], rec["nomenclature"],
                    rec["opened_at"], rec["description"], rec["performed_by"] or "",
                ),
                str(rec["id"]),
                " ".join((rec["stock_number"], rec["serial_number"], rec["nomenclature"])),
            )
            for rec in self._open_service_records
        )

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        button_id, label = {
            "weapons_table": ("send", "&Send to Maintenance"),
            "service_table": ("return", "&Return to Service"),
        }[event.data_table.id]
        show_count(self.query_one(f"#{button_id}", Button), label, len(event.data_table.checked))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "send":
            table = self.query_one("#weapons_table", CheckableDataTable)
            weapons = [self._weapons_in_room_by_id[i] for i in table.selected_ids()]
            if weapons:
                self.app.push_screen(OpenServiceModal(weapons), self._on_modal_result)
        elif event.button.id == "return":
            table = self.query_one("#service_table", CheckableDataTable)
            records = [self._open_service_records_by_id[i] for i in table.selected_ids()]
            if records:
                self.app.push_screen(CloseServiceModal(records), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
