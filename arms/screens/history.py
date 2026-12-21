"""History screens: sign-outs and service records for one weapon, sign-outs for one optic."""

from __future__ import annotations

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from arms import db
from arms.button import Button
from arms.screens.personnel import format_personnel_display
from arms.sortable import SortableDataTable


class HistoryScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self, item_id: int) -> None:
        super().__init__()
        self.item_id = item_id

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(id="title", classes="stats")
            yield Static(id="optics", classes="stats")
            yield Static("Sign-out history:", classes="stats")
            yield SortableDataTable(id="signout_history", cursor_type="row")
            yield Static("Service history:", classes="stats")
            yield SortableDataTable(id="service_history", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#signout_history", DataTable).add_columns(
            "Personnel", "Optic", "Signed Out At", "By", "Signed In At", "By", "Condition Out", "Condition In",
            "Notes Out", "Notes In",
        )
        self.query_one("#service_history", DataTable).add_columns(
            "Opened At", "Logged By", "Description", "Closed At", "Closed By", "Resolution", "Status"
        )
        self._reload()

    def _reload(self) -> None:
        weapon = db.get_weapon(self.app.conn, self.item_id)
        self.query_one("#title", Static).update(
            f"History - {weapon['nomenclature']} (Serial {weapon['serial_number']})"
        )

        optics = db.get_optics_for_item(self.app.conn, self.item_id)
        optics_display = ", ".join(f"{o['optic_type']} {o['serial_number']}" for o in optics)
        self.query_one("#optics", Static).update(f"Optics assigned now: {optics_display or 'none'}")

        signouts, services = db.item_history(self.app.conn, self.item_id)

        signout_table = self.query_one("#signout_history", DataTable)
        signout_table.clear()
        for s in signouts:
            personnel_display = format_personnel_display(
                s["personnel_name"], s["personnel_rank"] or "", s["personnel_section"] or ""
            )
            signout_table.add_row(
                personnel_display, escape(db.describe_signout_optics(s["optics"])),
                s["signed_out_at"], s["signed_out_by_name"],
                s["signed_in_at"] or "-", s["signed_in_by_name"] or "-",
                s["condition_out"] or "", s["condition_in"] or "",
                escape(s["notes"] or ""), escape(s["notes_in"] or ""),
            )
        signout_table.reset_sort_state()

        service_table = self.query_one("#service_history", DataTable)
        service_table.clear()
        for s in services:
            service_table.add_row(
                s["opened_at"], s["logged_by_name"], s["description"],
                s["closed_at"] or "-", s["closed_by_name"] or "-",
                s["resolution"] or "", s["status"],
            )
        service_table.reset_sort_state()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()

    def action_go_back(self) -> None:
        self.app.pop_screen()


class OpticHistoryScreen(Screen):
    """Every sign-out that recorded this optic, on whichever weapon."""

    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self, optic_id: int) -> None:
        super().__init__()
        self.optic_id = optic_id

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(id="title", classes="stats", markup=False)
            yield Static(id="assigned", classes="stats", markup=False)
            yield Static(id="unrecorded", classes="stats")
            yield SortableDataTable(id="optic_history", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        conn = self.app.conn
        optic = db.get_optic(conn, self.optic_id)
        self.query_one("#title", Static).update(
            f"History - {optic['optic_type']} (Serial {optic['serial_number']})"
        )
        assigned = "none"
        if optic["assigned_item_id"] is not None:
            weapon = db.get_weapon(conn, optic["assigned_item_id"])
            assigned = " ".join(
                filter(None, (weapon["stock_number"], weapon["nomenclature"], f"({weapon['serial_number']})"))
            )
        self.query_one("#assigned", Static).update(f"Weapon assigned now: {assigned}")

        # Don't let a gap in the records read as "never went out".
        missing = db.count_signouts_without_optic_record(conn)
        note = self.query_one("#unrecorded", Static)
        note.display = missing > 0
        note.update(f"Not included: {missing} older sign-out(s) with no optic recorded.")

        table = self.query_one("#optic_history", SortableDataTable)
        table.add_columns(
            "Stock #", "Weapon", "Personnel", "Signed Out", "Signed In",
            "Nomenclature", "Out By", "In By", "Notes Out", "Notes In",
        )
        rows = []
        for s in db.optic_history(conn, self.optic_id):
            personnel = format_personnel_display(
                s["personnel_name"], s["personnel_rank"] or "", s["personnel_section"] or ""
            )
            cells = (
                s["stock_number"], s["serial_number"], personnel, s["signed_out_at"],
                s["signed_in_at"] or "-", s["nomenclature"], s["signed_out_by_name"],
                s["signed_in_by_name"] or "-", s["notes"] or "", s["notes_in"] or "",
            )
            rows.append((tuple(escape(c) for c in cells), str(s["id"]), ""))
        table.load_rows(rows)
        table.focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()

    def action_go_back(self) -> None:
        self.app.pop_screen()
