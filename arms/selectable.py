"""CheckableDataTable: a SortableDataTable for picking several rows. Used by
MaintenanceScreen (both tables), SignInScreen and HandReceiptsScreen."""

from __future__ import annotations

from textual import events
from textual.binding import Binding
from textual.coordinate import Coordinate
from textual.message import Message
from textual.widgets import Button

from arms.sortable import SortableDataTable


def show_count(button: Button, label: str, count: int) -> None:
    """Label a button with how many ticked rows it will act on, if any."""
    button.label = f"{label} ({count})" if count else label
    button.refresh(layout=True)  # or it keeps its width and cuts the count off


class CheckableDataTable(SortableDataTable):
    """A DataTable whose rows are ticked with Space, Enter or a click, or a
    range at a time with Shift+Up/Down/PageUp/PageDown. Ticks belong to row
    keys, not positions, so they survive moving around, sorting, filtering and
    reloading - a batch can be picked across several filters. `checked` holds
    the ticked keys, including those of rows a filter is hiding, so screens
    should show how many there are. Every row's first cell must be "" (the
    "Sel" column)."""

    class CheckedChanged(Message):
        def __init__(self, data_table: "CheckableDataTable") -> None:
            self.data_table = data_table
            super().__init__()

    BINDINGS = [
        Binding("space,enter", "toggle_row", "Tick/untick", show=False),
        Binding("ctrl+a", "check_all", "Tick all", show=False),
        Binding("shift+up", "extend('cursor_up')", "Tick up", show=False),
        Binding("shift+down", "extend('cursor_down')", "Tick down", show=False),
        Binding("shift+pageup", "extend('page_up')", "Tick page up", show=False),
        Binding("shift+pagedown", "extend('page_down')", "Tick page down", show=False),
    ]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.checked: set[str] = set()
        # The Shift+ range in progress: (row it started on, row it ends on,
        # ticks from before it), or None.
        self._range: tuple[int, int, set[str]] | None = None

    def load_rows(self, rows) -> None:
        rows = list(rows)
        self.checked &= {key for _, key, _ in rows}
        super().load_rows(rows)
        self.post_message(self.CheckedChanged(self))

    def sort(self, *args, **kwargs):
        self._range = None  # its rows are about to move
        return super().sort(*args, **kwargs)

    def _render_filtered_rows(self) -> None:
        self._range = None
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
        self._range = None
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

    def action_extend(self, move: str) -> None:
        """Move the cursor and tick everything from where the range started.
        Moving back unticks again, except what was ticked before the range."""
        if self.row_count == 0:
            return
        if self._range is None or self._range[1] != self.cursor_row:
            self._range = (self.cursor_row, self.cursor_row, self.checked)  # the cursor moved since
        start, _, before = self._range
        getattr(self, f"action_{move}")()
        end = self.cursor_row
        low, high = sorted((start, end))
        self.set_checked(before | {self._row_key(i) for i in range(low, high + 1)})
        self._range = (start, end, before)

    def selected_ids(self) -> list[int]:
        """The ticked rows' keys as integers, or if nothing is ticked, just
        the highlighted row's - so acting on a single row needs no tick."""
        keys = [key for _, key, _ in self._all_rows if key in self.checked]
        if not keys and self.row_count:
            keys = [self._row_key(self.cursor_row)]
        return [int(key) for key in keys]

    def on_click(self, event: events.Click) -> None:
        # Not RowSelected: that only fires on a second click in the same cell.
        row_index = event.style.meta.get("row", -1)
        if 0 <= row_index < self.row_count:
            self._toggle(row_index)
