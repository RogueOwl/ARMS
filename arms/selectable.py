"""Two tables for picking several rows.

SelectableDataTable: spreadsheet-style range multi-select. Used by
MaintenanceScreen (both tables) and SignInScreen.
CheckableDataTable: ticks that stay put. Used by HandReceiptsScreen."""

from __future__ import annotations

from textual import events
from textual.binding import Binding
from textual.coordinate import Coordinate
from textual.message import Message

from arms.sortable import SortableDataTable


class SelectableDataTable(SortableDataTable):
    """A DataTable with spreadsheet-style range multi-select: Shift+Up/Down/
    PageUp/PageDown extend a selection from an anchor row to the cursor; plain
    cursor movement (arrows, PageUp/Down, or a click) collapses it back to
    just the row the cursor lands on. `selected_rows` holds the current
    selection (row indices); posts `SelectionChanged` whenever it changes.
    Built on SortableDataTable (see arms/sortable.py) rather than plain
    DataTable, so the ']'/'[' keyboard column-sort bindings come along too -
    screens using it react to its Sorted message to keep a position-based
    selection from silently pointing at the wrong rows after a resort (see e.g.
    MaintenanceScreen.on_sortable_data_table_sorted).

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

    def render_markers(self) -> None:
        """Write "*" into column 0 (the "Sel" column every user of this table
        puts first) for selected rows and clear it elsewhere. Only touches
        those cells via update_cell_at(), not a full clear()/add_row(), which
        would also reset the cursor and cause needless layout churn."""
        for row_index in range(self.row_count):
            marker = "*" if row_index in self.selected_rows else ""
            self.update_cell_at(Coordinate(row_index, 0), marker, update_width=False)

    def selected_ids(self) -> list[int]:
        """Integer row keys of the selected rows, top to bottom as displayed.
        Resolved through the table's own (sort-aware) position mapping, not
        assumed to match insertion order - a sort or filter would otherwise
        silently map positions to the wrong rows."""
        ids = []
        for row_index in sorted(self.selected_rows):
            row_key, _ = self.coordinate_to_cell_key(Coordinate(row_index, 0))
            ids.append(int(row_key.value))
        return ids


class CheckableDataTable(SortableDataTable):
    """A DataTable whose rows are ticked one by one, with Space, Enter or a
    click. Unlike SelectableDataTable's selection, ticks belong to row keys,
    not positions, so they survive moving around, sorting, filtering and
    reloading - a batch can be picked across several filters. `checked` holds
    the ticked keys, including those of rows a filter is hiding. Every row's
    first cell must be "" (the "Sel" column)."""

    class CheckedChanged(Message):
        def __init__(self, data_table: "CheckableDataTable") -> None:
            self.data_table = data_table
            super().__init__()

    BINDINGS = [
        Binding("space,enter", "toggle_row", "Tick/untick", show=False),
        Binding("ctrl+a", "check_all", "Tick all", show=False),
    ]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.checked: set[str] = set()

    def load_rows(self, rows) -> None:
        rows = list(rows)
        self.checked &= {key for _, key, _ in rows}
        super().load_rows(rows)

    def _render_filtered_rows(self) -> None:
        super()._render_filtered_rows()
        self._render_ticks()

    def _row_key(self, row_index: int) -> str:
        return self.coordinate_to_cell_key(Coordinate(row_index, 0)).row_key.value

    def _render_ticks(self) -> None:
        for row_index in range(self.row_count):
            marker = "*" if self._row_key(row_index) in self.checked else ""
            self.update_cell_at(Coordinate(row_index, 0), marker, update_width=False)

    def set_checked(self, keys: set[str]) -> None:
        self.checked = set(keys)
        self._render_ticks()
        self.post_message(self.CheckedChanged(self))

    def _toggle(self, row_index: int) -> None:
        self.set_checked(self.checked ^ {self._row_key(row_index)})

    def action_toggle_row(self) -> None:
        if self.row_count:
            self._toggle(self.cursor_row)

    def action_check_all(self) -> None:
        """Tick every row the filter shows, keeping ticks on hidden ones."""
        self.set_checked(self.checked | {self._row_key(i) for i in range(self.row_count)})

    def on_click(self, event: events.Click) -> None:
        # Not RowSelected: that only fires on a second click in the same cell.
        row_index = event.style.meta.get("row", -1)
        if 0 <= row_index < self.row_count:
            self._toggle(row_index)
