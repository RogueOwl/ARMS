"""Click-to-sort column headers, shared by every screen's DataTable.

Every table in the app only needs "click a header to sort ascending by it;
click the same header again to sort descending" - a free function wired up
via each screen's own on_data_table_header_selected, rather than a DataTable
subclass, since that's the only behavior involved and every screen already
owns its own table widget(s). Sort state (which column, which direction) is
stashed directly as two attributes on the DataTable instance instead of a
subclass for the same reason.

reset_sort_state() must be called after every table reload (right alongside
table.clear()/add_row()) - otherwise a header click right after a reload
could come out already reversed, left over from whatever was sorted before
the reload replaced all the rows.
"""

from __future__ import annotations

from textual.widgets import DataTable


def handle_header_selected(event: DataTable.HeaderSelected) -> None:
    table = event.data_table
    column_key = event.column_key
    reverse = (
        getattr(table, "_sort_column_key", None) == column_key
        and not getattr(table, "_sort_reverse", False)
    )
    table.sort(column_key, reverse=reverse)
    table._sort_column_key = column_key
    table._sort_reverse = reverse


def reset_sort_state(table: DataTable) -> None:
    table._sort_column_key = None
    table._sort_reverse = False
