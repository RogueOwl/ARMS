"""Maintenance screen: send weapons to service, and return them to service."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.coordinate import Coordinate
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Header, Input, Label, Static

from arms import db
from arms.sortable import FilterInput, SortableDataTable


class SelectableDataTable(SortableDataTable):
    """A DataTable with spreadsheet-style range multi-select: Shift+Up/Down/
    PageUp/PageDown extend a selection from an anchor row to the cursor; plain
    cursor movement (arrows, PageUp/Down, or a click) collapses it back to
    just the row the cursor lands on. `selected_rows` holds the current
    selection (row indices); posts `SelectionChanged` whenever it changes.
    Built on SortableDataTable (see arms/sortable.py) rather than plain
    DataTable, so the ']'/'[' keyboard column-sort bindings come along too -
    MaintenanceScreen reacts to its Sorted message to keep a position-based
    selection from silently pointing at the wrong rows after a resort (see
    its on_sortable_data_table_sorted).

    Deliberately doesn't use DataTable's own RowHighlighted message to detect
    "was this plain movement or an extend?" - that message is posted
    asynchronously, so a guard flag set/cleared around the synchronous action
    call doesn't reliably cover it (confirmed: it does not). Everything here
    happens synchronously within one action method call instead."""

    class SelectionChanged(Message):
        def __init__(self, data_table: "SelectableDataTable") -> None:
            self.data_table = data_table
            super().__init__()

    BINDINGS = [
        Binding("shift+up", "extend_up", "Extend selection up", show=False),
        Binding("shift+down", "extend_down", "Extend selection down", show=False),
        Binding("shift+pageup", "extend_page_up", "Extend selection page up", show=False),
        Binding("shift+pagedown", "extend_page_down", "Extend selection page down", show=False),
    ]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.selected_rows: set[int] = set()
        self._anchor_row: int | None = None

    def reset_selection(self, row: int = 0) -> None:
        """Jump the cursor to `row` and collapse the selection to just that
        row. Unlike move_cursor() alone, this keeps the anchor in sync -
        move_cursor() doesn't go through the action_cursor_* overrides, so it
        would otherwise leave a stale anchor from whatever happened before."""
        if self.row_count:
            self.move_cursor(row=row, column=0)
        self._anchor_row = row if self.row_count else None
        self.selected_rows = {row} if self.row_count else set()
        self.post_message(self.SelectionChanged(self))

    def _collapse_to_cursor(self) -> None:
        self._anchor_row = self.cursor_row
        self.selected_rows = {self.cursor_row} if self.row_count else set()
        self.post_message(self.SelectionChanged(self))

    def action_cursor_up(self) -> None:
        super().action_cursor_up()
        self._collapse_to_cursor()

    def action_cursor_down(self) -> None:
        super().action_cursor_down()
        self._collapse_to_cursor()

    def action_page_up(self) -> None:
        super().action_page_up()
        self._collapse_to_cursor()

    def action_page_down(self) -> None:
        super().action_page_down()
        self._collapse_to_cursor()

    def _extend(self, *, direction: int, page: bool) -> None:
        if self.row_count == 0:
            return
        if self._anchor_row is None:
            self._anchor_row = self.cursor_row
        if page:
            super().action_page_up() if direction < 0 else super().action_page_down()
        else:
            super().action_cursor_up() if direction < 0 else super().action_cursor_down()
        lo, hi = sorted((self._anchor_row, self.cursor_row))
        self.selected_rows = set(range(lo, hi + 1))
        self.post_message(self.SelectionChanged(self))

    def action_extend_up(self) -> None:
        self._extend(direction=-1, page=False)

    def action_extend_down(self) -> None:
        self._extend(direction=1, page=False)

    def action_extend_page_up(self) -> None:
        self._extend(direction=-1, page=True)

    def action_extend_page_down(self) -> None:
        self._extend(direction=1, page=True)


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
            "Sel", "Stock #", "Serial", "Nomenclature"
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
        self._weapons_in_room = db.list_weapons(self.app.conn, status="in_arms_room")
        self._weapons_in_room_by_id = {w["id"]: w for w in self._weapons_in_room}
        table = self.query_one("#weapons_table", SelectableDataTable)
        table.load_rows(
            (
                ("", weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"]),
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
        for row_index in range(table.row_count):
            marker = "*" if row_index in table.selected_rows else ""
            table.update_cell_at(Coordinate(row_index, 0), marker, update_width=False)

    @staticmethod
    def _row_id_at(table: SelectableDataTable, row_index: int) -> int:
        """The id of whatever row is currently displayed at row_index - looked
        up through the table's own (sort-aware) position mapping rather than
        assumed to match the cached list's insertion order, which a header-
        click sort would otherwise silently break."""
        row_key, _ = table.coordinate_to_cell_key(Coordinate(row_index, 0))
        return int(row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "send":
            table = self.query_one("#weapons_table", SelectableDataTable)
            weapons = [
                self._weapons_in_room_by_id[self._row_id_at(table, i)]
                for i in sorted(table.selected_rows)
            ]
            if weapons:
                self.app.push_screen(OpenServiceModal(weapons), self._on_modal_result)
        elif event.button.id == "return":
            table = self.query_one("#service_table", SelectableDataTable)
            records = [
                self._open_service_records_by_id[self._row_id_at(table, i)]
                for i in sorted(table.selected_rows)
            ]
            if records:
                self.app.push_screen(CloseServiceModal(records), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
