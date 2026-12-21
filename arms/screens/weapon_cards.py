"""DA 3749 screen: print weapons cards (equipment receipts), one per selected weapon.

Box 1 is the same for the whole arms room and is remembered, box 2 is the stock
number, box 6 always says Arms Room, and box 7 is whoever the weapon is assigned
to on the MAL, or blank to write in. Signature and grade are always written in.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, Label, Static, Switch

from arms import da3749, db
from arms.button import Button
from arms.screens.hand_receipts import MaterialNumbersModal
from arms.screens.personnel import format_personnel_display
from arms.screens.print_modal import PrintModal
from arms.screens.weapons import STATUS_LABELS
from arms.selectable import CheckableDataTable
from arms.sortable import FilterInput
from arms.toggle import TextSwitch

_UNIT_SETTING = "weapon_card_unit"
_DOUBLE_SIDED_SETTING = "weapon_card_double_sided"  # "on", or anything else for off


class PrintWeaponCardsModal(PrintModal):
    job_title = da3749.TITLE
    short_name = "DA3749"

    def __init__(self, cards: list[da3749.Card], double_sided: bool) -> None:
        super().__init__()
        self.cards = cards
        self.double_sided = double_sided
        # Single-sided cards are folded, so nothing may go on the back.
        self.sides = "two-sided-long-edge" if double_sided else "one-sided"
        count = len(cards)
        sheets = da3749.sheet_count(count, double_sided)
        self.heading = (
            f"Print {count} DA 3749{'s' if count != 1 else ''} on {sheets} "
            f"sheet{'s' if sheets != 1 else ''}, "
            + ("double-sided." if double_sided else "single-sided.")
        )
        if double_sided:
            self.heading += " A saved PDF must be printed double-sided, flipping on the long edge."

    def build_pdf(self) -> bytes:
        return da3749.build_pdf(self.cards, self.double_sided)


class WeaponCardsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(id="summary", classes="stats")
            yield FilterInput("card_weapons", "Filter by stock #, serial, nomenclature, or name...")
            yield CheckableDataTable(id="card_weapons", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Select &All", id="select_all")
                yield Button("Select &None", id="select_none")
            yield Label("1. UNIT/ORGANIZATION:")
            yield Input(
                db.get_setting(self.app.conn, _UNIT_SETTING),
                placeholder="Box 1 (e.g. HHC 1-22 IN)",
                id="unit",
            )
            with Horizontal(classes="field-row"):
                yield Label("Double-sided, 8 cards a sheet (needs a duplex printer):")
                yield TextSwitch(
                    db.get_setting(self.app.conn, _DOUBLE_SIDED_SETTING) == "on", id="double_sided"
                )
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Print / PDF...", id="print_cards", variant="primary")
                yield Button("&Material Numbers...", id="material_numbers")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#card_weapons", CheckableDataTable)
        table.add_columns("Sel", "Stock #", "Serial", "Nomenclature", "Assigned To", "Status")
        rows = []
        for w in db.list_weapons_with_mal(self.app.conn):
            assigned_to = (
                format_personnel_display(
                    w["personnel_name"], w["personnel_rank"] or "", w["personnel_section"] or ""
                )
                if w["assigned_personnel_id"]
                else ""
            )
            cells = (
                "", w["stock_number"], w["serial_number"], w["nomenclature"], assigned_to,
                STATUS_LABELS.get(w["status"], w["status"]),
            )  # fmt: skip
            rows.append((cells, str(w["id"]), " ".join(cells[:5])))
        table.load_rows(rows)
        self._update_summary()
        table.focus()

    def _update_summary(self) -> None:
        count = len(self.query_one("#card_weapons", CheckableDataTable).checked)
        double_sided = self.query_one("#double_sided", Switch).value
        sheets = da3749.sheet_count(count, double_sided)
        self.query_one("#summary", Static).update(
            f"One card per weapon. Space or click to select. "
            f"[b]Selected: {count}[/b] ({sheets} sheet{'s' if sheets != 1 else ''})"
        )

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        self._update_summary()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "unit":
            db.set_setting(self.app.conn, _UNIT_SETTING, event.value.strip())

    def on_switch_changed(self, event: Switch.Changed) -> None:
        db.set_setting(self.app.conn, _DOUBLE_SIDED_SETTING, "on" if event.value else "off")
        self._update_summary()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        table = self.query_one("#card_weapons", CheckableDataTable)
        error = self.query_one("#error", Label)
        error.update("")
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "select_all":
            table.action_check_all()
        elif button_id == "select_none":
            table.set_checked(set())
        elif button_id == "material_numbers":
            self.app.push_screen(MaterialNumbersModal())
        elif button_id == "print_cards":
            if not table.checked:
                error.update("Select at least one weapon above.")
                return
            cards = da3749.weapon_cards(
                self.app.conn,
                {int(key) for key in table.checked},
                self.query_one("#unit", Input).value.strip(),
            )
            double_sided = self.query_one("#double_sided", Switch).value
            self.app.push_screen(PrintWeaponCardsModal(cards, double_sided))

    def action_go_back(self) -> None:
        self.app.pop_screen()
