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

The sorted column's header grows a "▲"/"▼" suffix (via _refresh_header_labels)
so the sort - both which column and which direction - is visible without
having to notice a row reordering. add_columns() is overridden to remember
each column's original label text (in _base_column_labels) purely so the
arrow can be appended fresh each time rather than accumulating onto a label
that already has one stuck on it from a previous sort.
"""

from __future__ import annotations

from rich.text import Text

from textual.binding import Binding
from textual.message import Message
from textual.render import measure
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

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._base_column_labels: dict = {}

    def add_columns(self, *labels):
        keys = super().add_columns(*labels)
        for key, label in zip(keys, labels):
            if isinstance(label, tuple):
                label = label[0]
            self._base_column_labels[key] = label
        return keys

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
        self._refresh_header_labels()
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
        self._sort_column_key = column_key
        self._sort_reverse = reverse
        self._refresh_header_labels()
        self.sort(column_key, reverse=reverse)
        self.post_message(self.Sorted(self))

    def _refresh_header_labels(self) -> None:
        sort_column_key = getattr(self, "_sort_column_key", None)
        for key, column in self.columns.items():
            base = self._base_column_labels.get(key, column.label)
            base_text = Text.from_markup(base) if isinstance(base, str) else Text(base)
            if key == sort_column_key:
                arrow = "▼" if self._sort_reverse else "▲"
                column.label = Text.assemble(base_text, " ", arrow)
            else:
                column.label = base_text
            label_width = measure(self.app.console, column.label, 1)
            if label_width > column.content_width:
                column.content_width = label_width
        # sort() (called right after this by every caller) already bumps
        # _update_count and refreshes - but action_sort_reverse needs its
        # own, since it doesn't change row order and so can't rely on sort()
        # doing it as a side effect.
        self._require_update_dimensions = True
        self._update_count += 1
        self.refresh()

    def reset_sort_state(self) -> None:
        """Call after every table reload (right alongside clear()/add_row())
        - otherwise a sort right after a reload could come out already
        reversed, left over from whatever was sorted before the reload
        replaced all the rows."""
        self._sort_column_key = None
        self._sort_reverse = False
        self._sort_cursor_index = 0
        self._refresh_header_labels()
