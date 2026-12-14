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

Filtering: screens populate the table through load_rows() (not add_row()
directly), handing over every row along with the text it should be
searchable by. The table keeps that full list and set_filter() rebuilds the
visible rows from it on every keystroke of a FilterInput (below), keeping the
current sort and - if it's still visible - the row under the cursor. Posts
Filtered() afterward, for screens whose state depends on which row sits
where (same reasons they listen for Sorted).
"""

from __future__ import annotations

from rich.text import Text

from textual.binding import Binding
from textual.message import Message
from textual.render import measure
from textual.widgets import DataTable, Input


class SortableDataTable(DataTable):
    class Sorted(Message):
        def __init__(self, data_table: "SortableDataTable") -> None:
            self.data_table = data_table
            super().__init__()

    class Filtered(Message):
        def __init__(self, data_table: "SortableDataTable") -> None:
            self.data_table = data_table
            super().__init__()

    BINDINGS = [
        Binding("/", "focus_filter", "Filter", show=False),
        Binding("]", "sort_next_column", "Sort: next column", show=False),
        Binding("[", "sort_prev_column", "Sort: previous column", show=False),
        Binding("r", "sort_reverse", "Sort: reverse direction", show=False),
    ]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._base_column_labels: dict = {}
        # (cells, key, search_text) for every row, visible or filtered out.
        self._all_rows: list[tuple[tuple, str, str]] = []
        self._filter_text = ""

    def add_columns(self, *labels):
        keys = super().add_columns(*labels)
        for key, label in zip(keys, labels):
            if isinstance(label, tuple):
                label = label[0]
            self._base_column_labels[key] = label
        return keys

    def load_rows(self, rows) -> None:
        """Replace the table's contents. `rows` is an iterable of
        (cells, key, search_text) - search_text is what the filter box
        matches against (case-insensitive substring), so each screen decides
        which fields are searchable. Resets the sort, like every reload did
        before filtering existed, but keeps whatever filter is typed."""
        self._all_rows = [(tuple(cells), key, search_text.casefold()) for cells, key, search_text in rows]
        self._render_filtered_rows()
        self.reset_sort_state()

    def set_filter(self, text: str) -> None:
        self._filter_text = text.strip().casefold()
        cursor_key = None
        if self.row_count:
            cursor_key, _ = self.coordinate_to_cell_key(self.cursor_coordinate)
        self._render_filtered_rows()
        sort_column_key = getattr(self, "_sort_column_key", None)
        if sort_column_key is not None:
            self.sort(sort_column_key, reverse=self._sort_reverse)
        if cursor_key is not None and cursor_key in self.rows:
            self.move_cursor(row=self.get_row_index(cursor_key))
        self.post_message(self.Filtered(self))

    def _render_filtered_rows(self) -> None:
        self.clear()
        needle = self._filter_text
        for cells, key, search_text in self._all_rows:
            if not needle or needle in search_text:
                self.add_row(*cells, key=key)

    def action_focus_filter(self) -> None:
        for filter_input in self.screen.query(FilterInput):
            if filter_input.table_id == self.id:
                filter_input.focus()
                return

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


class FilterInput(Input):
    """A search box that filters the SortableDataTable with id `table_id` as
    you type. Enter or Down hands focus to the table (so arrow keys, sorting
    and selection work right away); '/' in the table comes back here."""

    BINDINGS = [Binding("down", "focus_table", "To table", show=False)]

    def __init__(self, table_id: str, placeholder: str = "Filter...", **kwargs) -> None:
        super().__init__(placeholder=placeholder, classes="filter", **kwargs)
        self.table_id = table_id

    def _table(self) -> SortableDataTable:
        return self.screen.query_one(f"#{self.table_id}", SortableDataTable)

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self._table().set_filter(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_focus_table()

    def action_focus_table(self) -> None:
        self._table().focus()
