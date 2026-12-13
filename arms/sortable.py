"""SortableDataTable: click a header, or - no mouse needed - press ']'/'['
to cycle which column is targeted and immediately sort ascending by it, or
'r' to reverse whichever column is currently sorted. Every DataTable in the
app uses this subclass instead of plain DataTable, since this is a terminal
UI that may run on a headless box with no pointing device at all - sorting
can't be mouse-only.

'r' is a separate binding rather than "press ']' again on the same column
to reverse it" (which is what a second click on the same header does) -
cycling always moves to an *adjacent* column, so pressing ']' enough times
to wrap all the way back around lands on the same column only after passing
through every other one, each of which overwrites "the last sorted column"
along the way. There is no sequence of plain ']'/'[' presses that can ever
land on the same column twice in a row, so reversing needs its own key.

Both the header-click path and all three keyboard bindings funnel through
_sort_by_column(), which posts Sorted() afterward so a screen can react the
same way regardless of which path triggered the sort - see MaintenanceScreen
(resets a position-based selection that a resort would otherwise leave
pointing at the wrong rows) and SignOutScreen (re-syncs its MAL auto-fill to
whichever weapon ends up under the cursor after the table reorders).
"""

from __future__ import annotations

from textual.binding import Binding
from textual.message import Message
from textual.widgets import DataTable


class SortableDataTable(DataTable):
    class Sorted(Message):
        def __init__(self, data_table: "SortableDataTable") -> None:
            self.data_table = data_table
            super().__init__()

    BINDINGS = [
        Binding("]", "sort_next_column", "Sort: next column", show=False),
        Binding("[", "sort_prev_column", "Sort: previous column", show=False),
        Binding("r", "sort_reverse", "Sort: reverse direction", show=False),
    ]

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        # Caught here, on the table itself, before this would otherwise just
        # bubble straight to the screen - a header click and the keyboard
        # bindings below both end up going through the same _sort_by_column().
        self._sort_by_column(event.column_key)

    def action_sort_next_column(self) -> None:
        self._cycle_sort(1)

    def action_sort_prev_column(self) -> None:
        self._cycle_sort(-1)

    def action_sort_reverse(self) -> None:
        column_key = getattr(self, "_sort_column_key", None)
        if column_key is None:
            return
        self._sort_reverse = not self._sort_reverse
        self.sort(column_key, reverse=self._sort_reverse)
        self.post_message(self.Sorted(self))

    def _cycle_sort(self, offset: int) -> None:
        columns = self.ordered_columns
        if not columns:
            return
        index = (getattr(self, "_sort_cursor_index", 0) + offset) % len(columns)
        self._sort_cursor_index = index
        self._sort_by_column(columns[index].key)

    def _sort_by_column(self, column_key) -> None:
        reverse = (
            getattr(self, "_sort_column_key", None) == column_key
            and not getattr(self, "_sort_reverse", False)
        )
        self.sort(column_key, reverse=reverse)
        self._sort_column_key = column_key
        self._sort_reverse = reverse
        self.post_message(self.Sorted(self))

    def reset_sort_state(self) -> None:
        """Call after every table reload (right alongside clear()/add_row())
        - otherwise a sort right after a reload could come out already
        reversed, left over from whatever was sorted before the reload
        replaced all the rows."""
        self._sort_column_key = None
        self._sort_reverse = False
        self._sort_cursor_index = 0
