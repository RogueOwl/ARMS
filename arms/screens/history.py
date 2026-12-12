"""Item history screen: checkout and service record timeline for one item."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Static

from arms import db


class HistoryScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self, item_id: int) -> None:
        super().__init__()
        self.item_id = item_id

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(id="title", classes="stats")
            yield Static("Checkout history:", classes="stats")
            yield DataTable(id="checkout_history", cursor_type="row")
            yield Static("Service history:", classes="stats")
            yield DataTable(id="service_history", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#checkout_history", DataTable).add_columns(
            "Borrower", "Checked Out At", "By", "Checked In At", "By", "Condition Out", "Condition In"
        )
        self.query_one("#service_history", DataTable).add_columns(
            "Opened At", "Logged By", "Description", "Closed At", "Closed By", "Resolution", "Status"
        )
        self._reload()

    def _reload(self) -> None:
        item = db.get_item(self.app.conn, self.item_id)
        self.query_one("#title", Static).update(
            f"History - {item['nomenclature']} (Serial {item['serial_number']})"
        )
        checkouts, services = db.item_history(self.app.conn, self.item_id)

        checkout_table = self.query_one("#checkout_history", DataTable)
        checkout_table.clear()
        for c in checkouts:
            checkout_table.add_row(
                c["borrower_name"], c["checked_out_at"], c["checked_out_by_name"],
                c["checked_in_at"] or "-", c["checked_in_by_name"] or "-",
                c["condition_out"] or "", c["condition_in"] or "",
            )

        service_table = self.query_one("#service_history", DataTable)
        service_table.clear()
        for s in services:
            service_table.add_row(
                s["opened_at"], s["logged_by_name"], s["description"],
                s["closed_at"] or "-", s["closed_by_name"] or "-",
                s["resolution"] or "", s["status"],
            )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()

    def action_go_back(self) -> None:
        self.app.pop_screen()
