"""Maintenance screen: send weapons to service, and return them to service."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Header, Input, Label, Static

from arms import db
from arms.selectable import SelectableDataTable
from arms.sortable import FilterInput, SortableDataTable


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
        for weapon_row in self.weapon_rows:
            db.open_service_record(
                self.app.conn, weapon_row["id"], self.app.current_user["id"],
                opened_at, description, performed_by,
            )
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
        for record_row in self.record_rows:
            db.close_service_record(
                self.app.conn, record_row["id"], self.app.current_user["id"], closed_at, resolution
            )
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
                "Weapons in arms room (Shift+Up/Down or Shift+PageUp/PageDown to "
                "select several, then send to maintenance together):",
                classes="stats",
            )
            yield FilterInput("weapons_table", "Filter by stock #, serial, or nomenclature...")
            yield SelectableDataTable(id="weapons_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Send to Maintenance", id="send", variant="primary")

            yield Static(
                "Open service records (Shift+Up/Down or Shift+PageUp/PageDown to "
                "select several, then return them to service together):",
                classes="stats",
            )
            yield FilterInput("service_table", "Filter by stock #, serial, or nomenclature...")
            yield SelectableDataTable(id="service_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Return to Service", id="return", variant="primary")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#weapons_table", SelectableDataTable).add_columns(
            "Sel", "Stock #", "Serial", "Nomenclature", "Last Maintenance"
        )
        self.query_one("#service_table", SelectableDataTable).add_columns(
            "Sel", "Stock #", "Serial", "Nomenclature", "Opened At", "Description", "Performed By"
        )
        self._reload()
        # Shift+Up/Down only reach a table's bindings while it has focus -
        # without this, a user would have to click/Tab onto it first before
        # multi-select would work at all.
        self.query_one("#weapons_table", SelectableDataTable).focus()

    def on_screen_resume(self) -> None:
        self._reload()
        self.query_one("#weapons_table", SelectableDataTable).focus()

    def _reload(self) -> None:
        self._weapons_in_room = db.list_weapons_with_last_activity(
            self.app.conn, status="in_arms_room"
        )
        self._weapons_in_room_by_id = {w["id"]: w for w in self._weapons_in_room}
        table = self.query_one("#weapons_table", SelectableDataTable)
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
        table.reset_selection(0)
        self._render_selection(table)

        self._open_service_records = db.list_open_service_records(self.app.conn)
        self._open_service_records_by_id = {r["id"]: r for r in self._open_service_records}
        service_table = self.query_one("#service_table", SelectableDataTable)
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
        service_table.reset_selection(0)
        self._render_selection(service_table)

    def on_selectable_data_table_selection_changed(
        self, event: SelectableDataTable.SelectionChanged
    ) -> None:
        self._render_selection(event.data_table)

    def on_sortable_data_table_sorted(self, event: SortableDataTable.Sorted) -> None:
        # Sorting (by header click or the ']'/'[' keyboard bindings) moves
        # which weapon/record sits at each row position, so any existing
        # selection (which is position-based - see SelectableDataTable's
        # docstring) no longer points at the rows it used to. Collapse back
        # to just row 0 rather than leave a selection that now silently
        # refers to different rows than what's highlighted.
        table = event.data_table
        table.reset_selection(0)
        self._render_selection(table)

    def on_sortable_data_table_filtered(self, event: SortableDataTable.Filtered) -> None:
        # Filtering rebuilds the rows, so position-based selection is stale
        # for the same reason as after a sort. Keep the cursor row (the
        # table restores it if it's still visible) and collapse to that.
        table = event.data_table
        table.reset_selection(table.cursor_row)
        self._render_selection(table)

    def _render_selection(self, table: SelectableDataTable) -> None:
        table.render_markers()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "send":
            table = self.query_one("#weapons_table", SelectableDataTable)
            weapons = [self._weapons_in_room_by_id[i] for i in table.selected_ids()]
            if weapons:
                self.app.push_screen(OpenServiceModal(weapons), self._on_modal_result)
        elif event.button.id == "return":
            table = self.query_one("#service_table", SelectableDataTable)
            records = [self._open_service_records_by_id[i] for i in table.selected_ids()]
            if records:
                self.app.push_screen(CloseServiceModal(records), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
