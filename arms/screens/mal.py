"""MAL (Master Authorization List) screen: assign/unassign personnel to weapons.

Mirrors arms/screens/optics.py's Assign/Unassign pattern, just in the other
direction - weapon -> personnel instead of optic -> weapon. Each weapon has
at most one assigned_personnel_id (nullable column on weapons, no history
table - same "current state only" choice already used for
optics.assigned_item_id). Sign Out reads this column to auto-fill its
personnel field for whichever weapon is selected there.

PrintMALModal prints the whole list, or saves it as a PDF to print later.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Label, Select, Static

from arms import db
from arms.button import Button
from arms.mal_report import TITLE, build_mal_pdf
from arms.screens.personnel import format_personnel_display
from arms.screens.print_modal import PrintModal
from arms.sortable import FilterInput, SortableDataTable


class AssignMALModal(ModalScreen[bool]):
    def __init__(self, weapon_row) -> None:
        super().__init__()
        self.weapon_row = weapon_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(
                f"Assign MAL - {self.weapon_row['stock_number']} / {self.weapon_row['serial_number']}",
                classes="stats",
            )
            yield Select([], id="personnel", prompt="Select personnel")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Assign", variant="primary", id="assign")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        select = self.query_one("#personnel", Select)
        options = [
            (format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or ""), p["id"])
            for p in db.list_personnel(self.app.conn)
        ]
        select.set_options(options)
        if self.weapon_row["assigned_personnel_id"]:
            select.value = self.weapon_row["assigned_personnel_id"]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        select = self.query_one("#personnel", Select)
        error = self.query_one("#error", Label)
        if select.is_blank():
            error.update("Select personnel.")
            return
        db.assign_personnel(self.app.conn, self.weapon_row["id"], select.value)
        self.dismiss(True)


class PrintMALModal(PrintModal):
    heading = "Print MAL - all weapons, grouped by name"
    job_title = TITLE
    short_name = "MAL"
    double_sided_setting = "mal_double_sided"

    def build_pdf(self) -> bytes:
        return build_mal_pdf(self.app.conn)


class MALScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Assign personnel to weapons. Sign Out auto-fills the assigned "
                "person for whichever weapon is selected there.",
                classes="stats",
            )
            yield FilterInput("mal_table", "Filter by stock #, serial, or assigned name...")
            yield SortableDataTable(id="mal_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Assign", id="assign", variant="primary")
                yield Button("&Unassign", id="unassign")
            # Second row: four buttons in one run off an 80-column terminal.
            with Horizontal(classes="actions"):
                yield Button("&Print / PDF...", id="print_mal")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#mal_table", DataTable)
        table.add_columns("Stock #", "Serial", "Nomenclature", "Assigned To")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#mal_table", SortableDataTable)
        rows = []
        for w in db.list_weapons_with_mal(self.app.conn):
            assigned_to = (
                format_personnel_display(
                    w["personnel_name"], w["personnel_rank"] or "", w["personnel_section"] or ""
                )
                if w["assigned_personnel_id"]
                else ""
            )
            cells = (w["stock_number"], w["serial_number"], w["nomenclature"], assigned_to)
            search = " ".join((w["stock_number"], w["serial_number"], w["nomenclature"], assigned_to))
            rows.append((cells, str(w["id"]), search))
        table.load_rows(rows)

    def _selected_weapon(self):
        table = self.query_one("#mal_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_weapon(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "assign":
            weapon = self._selected_weapon()
            if weapon is not None:
                self.app.push_screen(AssignMALModal(weapon), self._on_modal_result)
        elif event.button.id == "print_mal":
            self.app.push_screen(PrintMALModal())
        elif event.button.id == "unassign":
            weapon = self._selected_weapon()
            if weapon is not None:
                db.unassign_personnel(self.app.conn, weapon["id"])
                self._reload()

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
