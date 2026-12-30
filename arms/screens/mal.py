"""MAL (Master Authorization List) screen: assign/unassign personnel to weapons.

Mirrors arms/screens/optics.py's Assign/Unassign pattern, just in the other
direction - weapon -> personnel instead of optic -> weapon. Each weapon has
at most one assigned_personnel_id (nullable column on weapons, no history
table - same "current state only" choice already used for
optics.assigned_item_id). Sign Out reads this column to auto-fill its
personnel field for whichever weapon is selected there.

It also shows which weapons cards (DA 3749) are out. Those are issued and turned
in on the Personnel screen, and don't depend on the assignment: several people
can have a card for the same weapon, assigned to them or not.

PrintMALModal prints the whole list, or saves it as a PDF to print later.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Label, Select, Static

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


def cards_by_weapon(conn) -> dict[int, list]:
    """The weapons cards that are out, for each weapon that has any."""
    cards: dict[int, list] = {}
    for card in db.list_weapon_cards(conn):
        cards.setdefault(card["weapon_id"], []).append(card)
    return cards


def card_lines(weapon, cards: list) -> list[str]:
    """When each of the weapon's cards was issued: first to who it's assigned
    to, as just the date, then to anyone else, with their name."""
    own, others = [], []
    for card in cards:
        if card["personnel_id"] == weapon["assigned_personnel_id"]:
            own.append(card["issued_at"])
        else:
            holder = format_personnel_display(
                card["personnel_name"], card["personnel_rank"] or "", card["personnel_section"] or ""
            )
            others.append(f"{card['issued_at']} to {holder}")
    return own + others


class MALScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Assign personnel to weapons, which Sign Out then fills in. "
                "Weapons cards are issued and turned in on the Personnel screen.",
                classes="stats",
            )
            yield FilterInput("mal_table", "Filter by stock #, serial, name, or 'not issued'...")
            yield SortableDataTable(id="mal_table", cursor_type="row")
            with Horizontal(classes="actions compact"):
                yield Button("&Assign", id="assign", variant="primary")
                yield Button("&Unassign", id="unassign")
                yield Button("&Print / PDF...", id="print_mal")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#mal_table", SortableDataTable)
        # Nomenclature last, so that the card is in view on an 80-column terminal.
        table.add_columns("Stock #", "Serial", "Assigned To", "Card Issued", "Nomenclature")
        self._reload()
        table.focus()

    def on_screen_resume(self) -> None:
        self._reload()
        self.query_one("#mal_table", SortableDataTable).focus()

    def _reload(self) -> None:
        table = self.query_one("#mal_table", SortableDataTable)
        cursor_key = None
        if table.row_count:
            cursor_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        cards = cards_by_weapon(self.app.conn)
        rows = []
        for w in db.list_weapons_with_mal(self.app.conn):
            weapon_cards = cards.get(w["id"], [])
            issued = card_lines(w, weapon_cards)
            assigned_to = ""
            if w["assigned_personnel_id"]:
                assigned_to = format_personnel_display(
                    w["personnel_name"], w["personnel_rank"] or "", w["personnel_section"] or ""
                )
                if w["assigned_personnel_id"] not in {c["personnel_id"] for c in weapon_cards}:
                    issued.insert(0, "Not issued")
            cells = (w["stock_number"], w["serial_number"], assigned_to, "; ".join(issued), w["nomenclature"])
            rows.append((cells, str(w["id"]), " ".join(cells)))
        table.load_rows(rows)
        if cursor_key is not None and cursor_key in table.rows:
            table.move_cursor(row=table.get_row_index(cursor_key))

    def _selected_weapon(self):
        table = self.query_one("#mal_table", SortableDataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_weapon(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "print_mal":
            self.app.push_screen(PrintMALModal())
        else:
            weapon = self._selected_weapon()
            if weapon is None:
                return
            if button_id == "assign":
                self.app.push_screen(
                    AssignMALModal(weapon), lambda done: self._on_assignment_changed(weapon) if done else None
                )
            elif button_id == "unassign":
                db.unassign_personnel(self.app.conn, weapon["id"])
                self._on_assignment_changed(weapon)

    def _on_assignment_changed(self, before) -> None:
        """Say so if the person it was assigned to still has its card."""
        self._reload()
        after = db.get_weapon(self.app.conn, before["id"])
        if after is None or after["assigned_personnel_id"] == before["assigned_personnel_id"]:
            return
        for card in cards_by_weapon(self.app.conn).get(before["id"], []):
            if card["personnel_id"] == before["assigned_personnel_id"]:
                holder = format_personnel_display(
                    card["personnel_name"], card["personnel_rank"] or "", card["personnel_section"] or ""
                )
                self.app.notify(
                    f"{holder} still has a weapons card for {card['stock_number']} / {card['serial_number']}. "
                    "Turn it in on the Personnel screen once it's back.",
                    severity="warning", timeout=15, markup=False,
                )  # fmt: skip

    def action_go_back(self) -> None:
        self.app.pop_screen()
