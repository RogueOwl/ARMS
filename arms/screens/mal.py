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

import asyncio
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from arms import db, printing
from arms.mal_report import TITLE, build_mal_pdf
from arms.screens.personnel import format_personnel_display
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
                yield Button("Assign", variant="primary", id="assign")
                yield Button("Cancel", id="cancel")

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


def _default_pdf_path() -> Path:
    """A dated file name that isn't taken yet, in ~/Documents if there is one."""
    folder = Path.home() / "Documents"
    if not folder.is_dir():
        folder = Path.home()
    stem = f"MAL-{db.now_str()}"
    path = folder / f"{stem}.pdf"
    number = 2
    while path.exists():
        path = folder / f"{stem}-{number}.pdf"
        number += 1
    return path


class PrintMALModal(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Print MAL - all weapons, grouped by name", classes="stats")
            yield Select([], id="printer", prompt="Looking for printers...", disabled=True)
            yield Input(value=str(_default_pdf_path()), placeholder="PDF file", id="pdf_path")
            # markup=False: shows file paths and messages from the print system.
            yield Label("", id="print_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("Print", variant="primary", id="print", disabled=True)
                yield Button("Save PDF", id="save_pdf")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#pdf_path", Input).focus()
        self.run_worker(self._load_printers())

    async def _load_printers(self) -> None:
        printers, default = await asyncio.to_thread(printing.list_printers)
        select = self.query_one("#printer", Select)
        if not printers:
            select.prompt = "No printers - add one on the Printers screen"
            return
        select.prompt = "Select printer"
        select.set_options([(name, name) for name in printers])
        if default or len(printers) == 1:
            select.value = default or printers[0]
        select.disabled = False
        self.query_one("#print", Button).disabled = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "save_pdf":
            self._save_pdf()
        elif event.button.id == "print":
            select = self.query_one("#printer", Select)
            if select.is_blank():
                self.query_one("#print_error", Label).update("Select a printer.")
                return
            # Until lp answers, a second press would queue a second copy.
            self._set_busy(True)
            self.run_worker(self._print(select.value))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not self.query_one("#save_pdf", Button).disabled:
            self._save_pdf()

    def _set_busy(self, busy: bool) -> None:
        for button in self.query(Button):
            button.disabled = busy

    async def _print(self, printer: str) -> None:
        data = build_mal_pdf(self.app.conn)
        try:
            await asyncio.to_thread(printing.print_pdf, data, printer, TITLE)
        except printing.PrintError as exc:
            self.query_one("#print_error", Label).update(str(exc))
            self._set_busy(False)
            return
        self.app.notify(f"MAL sent to {printer}.", markup=False)
        self.dismiss(True)

    def _save_pdf(self) -> None:
        error = self.query_one("#print_error", Label)
        text = self.query_one("#pdf_path", Input).value.strip()
        if not text:
            error.update("Enter a file name for the PDF.")
            return
        try:
            path = Path(text).expanduser().absolute()
            if path.suffix.lower() != ".pdf":
                path = path.with_name(path.name + ".pdf")
            data = build_mal_pdf(self.app.conn)
            with path.open("xb") as file:  # "x": never overwrite an existing file
                file.write(data)
        except FileExistsError:
            error.update("That file already exists - choose another name.")
            return
        except (OSError, RuntimeError, ValueError) as exc:
            error.update(f"Could not save: {getattr(exc, 'strerror', None) or exc}")
            return
        self.app.notify(f"MAL saved to {path}", markup=False)
        self.dismiss(True)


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
                yield Button("Assign", id="assign", variant="primary")
                yield Button("Unassign", id="unassign")
            # Second row: four buttons in one run off an 80-column terminal.
            with Horizontal(classes="actions"):
                yield Button("Print / PDF...", id="print_mal")
                yield Button("Back", id="back")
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
