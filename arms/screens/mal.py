"""MAL (Master Authorization List) screen: assign/unassign personnel to weapons.

Mirrors arms/screens/optics.py's Assign/Unassign pattern, just in the other
direction - weapon -> personnel instead of optic -> weapon. Each weapon has
at most one assigned_personnel_id (nullable column on weapons, no history
table - same "current state only" choice already used for
optics.assigned_item_id). Sign Out reads this column to auto-fill its
personnel field for whichever weapon is selected there.

Weapons cards (DA 3749) are tracked here too: who has a weapon's card, and since
when. That's separate from the assignment, because someone can still have the
card of a weapon that has been reassigned. It stays recorded until turned in.

PrintMALModal prints the whole list, or saves it as a PDF to print later.
PrintCardLogModal prints blank pages to log cards on by hand.
"""

from __future__ import annotations

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Input, Label, Select, Static

from arms import card_log, db
from arms.button import Button
from arms.mal_report import TITLE, build_mal_pdf, card_holder, card_issued
from arms.screens.armorers import ConfirmModal
from arms.screens.personnel import format_personnel_display
from arms.screens.print_modal import PrintModal
from arms.selectable import CheckableDataTable, show_count
from arms.sortable import FilterInput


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


def _weapon_names(weapons: list) -> str:
    return ", ".join(f"{w['stock_number']} / {w['serial_number']}" for w in weapons)


class IssueCardModal(ModalScreen[bool]):
    """Takes a list of weapons, so that a batch can share one date."""

    def __init__(self, weapon_rows: list, skipped: int) -> None:
        super().__init__()
        self.weapon_rows = weapon_rows
        self.skipped = skipped

    def compose(self) -> ComposeResult:
        if len(self.weapon_rows) == 1:
            weapon = self.weapon_rows[0]
            person = format_personnel_display(
                weapon["personnel_name"], weapon["personnel_rank"] or "", weapon["personnel_section"] or ""
            )
            heading = "Issue Weapons Card"
            text = f"{_weapon_names(self.weapon_rows)} to {person}"
        else:
            heading = f"Issue {len(self.weapon_rows)} Weapons Cards, each to the person assigned"
            text = _weapon_names(self.weapon_rows)
        if self.skipped:
            text += f"\n\nLeft out, as they're not assigned or their card is already out: {self.skipped}."
        # The list can be long, so it's below the buttons, and scrolls.
        with VerticalScroll(classes="form-box dialog"):
            yield Static(heading, classes="stats")
            yield Input(db.now_str(), placeholder="Issued on (YYYY-MM-DD)", id="issued_at")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Issue", variant="primary", id="issue")
                yield Button("&Cancel", id="cancel")
            yield Static(text, id="issue_text", markup=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        issued_at = db.parse_date(self.query_one("#issued_at", Input).value)
        if issued_at is None:
            self.query_one("#error", Label).update("Enter the date as YYYY-MM-DD.")
            return
        outdated = 0
        for weapon in self.weapon_rows:
            try:
                db.issue_weapon_card(
                    self.app.conn, weapon["id"], weapon["assigned_personnel_id"], issued_at
                )
            except db.OutdatedError:
                outdated += 1
        if outdated:
            self.app.notify(
                f"Changed by someone else meanwhile, so not issued: {outdated}.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        self.dismiss(True)


class PrintMALModal(PrintModal):
    heading = "Print MAL - all weapons, grouped by name"
    job_title = TITLE
    short_name = "MAL"
    double_sided_setting = "mal_double_sided"

    def build_pdf(self) -> bytes:
        return build_mal_pdf(self.app.conn)


class PrintCardLogModal(PrintModal):
    heading = "Print a blank weapons card log, to write in by hand"
    job_title = card_log.TITLE
    short_name = "Card Log"
    sides = "one-sided"

    def compose_options(self) -> ComposeResult:
        with Horizontal(classes="field-row"):
            yield from self.compose_copies()

    def build_pdf(self) -> bytes:
        return card_log.build_pdf()


class MALScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self) -> None:
        super().__init__()
        self._weapons_by_id: dict = {}

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Assign personnel to weapons, which Sign Out then fills in, and record "
                "weapons cards. Space selects several, for their cards.",
                classes="stats",
            )
            yield FilterInput("mal_table", "Filter by stock #, serial, name, or 'not issued'...")
            yield CheckableDataTable(id="mal_table", cursor_type="row")
            with Horizontal(classes="actions compact"):
                yield Button("&Assign", id="assign", variant="primary")
                yield Button("&Unassign", id="unassign")
                yield Button("&Print / PDF...", id="print_mal")
                yield Button("Card &Log...", id="card_log")
            # Second row: more than these run off an 80-column terminal.
            with Horizontal(classes="actions"):
                yield Button("&Issue Card", id="issue_card")
                yield Button("&Turn In Card", id="turn_in_card")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#mal_table", CheckableDataTable)
        # Nomenclature last, so that the card is in view on an 80-column terminal.
        table.add_columns("Sel", "Stock #", "Serial", "Assigned To", "Card Issued", "Nomenclature")
        self._reload()
        # Space and Shift+ only select while the table has focus.
        table.focus()

    def on_screen_resume(self) -> None:
        self._reload()
        self.query_one("#mal_table", CheckableDataTable).focus()

    def _reload(self) -> None:
        table = self.query_one("#mal_table", CheckableDataTable)
        cursor_key = None
        if table.row_count:
            cursor_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        weapons = db.list_weapons_with_mal(self.app.conn)
        self._weapons_by_id = {w["id"]: w for w in weapons}
        rows = []
        for w in weapons:
            assigned_to = (
                format_personnel_display(
                    w["personnel_name"], w["personnel_rank"] or "", w["personnel_section"] or ""
                )
                if w["assigned_personnel_id"]
                else ""
            )
            card = card_issued(w) or ("Not issued" if assigned_to else "")
            cells = ("", w["stock_number"], w["serial_number"], assigned_to, card, w["nomenclature"])
            rows.append((cells, str(w["id"]), " ".join(cells)))
        table.load_rows(rows)
        if cursor_key is not None and cursor_key in table.rows:
            table.move_cursor(row=table.get_row_index(cursor_key))

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        count = len(event.data_table.checked)
        for button_id, label in (
            ("assign", "&Assign"),
            ("unassign", "&Unassign"),
            ("issue_card", "&Issue Card"),
            ("turn_in_card", "&Turn In Card"),
        ):
            show_count(self.query_one(f"#{button_id}", Button), label, count)
        # These two are for one weapon at a time.
        self.query_one("#assign", Button).disabled = count > 1
        self.query_one("#unassign", Button).disabled = count > 1

    def _selected_weapons(self) -> list:
        """The ticked weapons, or else the highlighted one, as last loaded."""
        ids = self.query_one("#mal_table", CheckableDataTable).selected_ids()
        return [self._weapons_by_id[weapon_id] for weapon_id in ids]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "back":
            self.app.pop_screen()
            return
        if button_id == "print_mal":
            self.app.push_screen(PrintMALModal())
            return
        if button_id == "card_log":
            self.app.push_screen(PrintCardLogModal())
            return
        weapons = self._selected_weapons()
        if not weapons:
            return
        if button_id == "issue_card":
            self._issue_cards(weapons)
        elif button_id == "turn_in_card":
            self._turn_in_cards(weapons)
        elif len(weapons) > 1:
            return  # pressed before the button was disabled
        elif button_id == "assign":
            weapon_id = weapons[0]["id"]
            self.app.push_screen(
                AssignMALModal(weapons[0]), lambda done: self._on_assignment_changed(weapon_id) if done else None
            )
        elif button_id == "unassign":
            db.unassign_personnel(self.app.conn, weapons[0]["id"])
            self._on_assignment_changed(weapons[0]["id"])

    def _on_assignment_changed(self, weapon_id: int) -> None:
        self._finish()
        weapon = self._weapons_by_id.get(weapon_id)
        if (
            weapon is not None
            and weapon["card_personnel_id"]
            and weapon["card_personnel_id"] != weapon["assigned_personnel_id"]
        ):
            self.app.notify(
                f"{card_holder(weapon)} still has the weapons card for {_weapon_names([weapon])}. "
                "Use Turn In Card once it's back.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip

    def _issue_cards(self, weapons: list) -> None:
        ready = [w for w in weapons if w["assigned_personnel_id"] and not w["card_personnel_id"]]
        if ready:
            self.app.push_screen(IssueCardModal(ready, len(weapons) - len(ready)), self._on_modal_result)
            return
        if len(weapons) > 1:
            message = "None of these can be issued: they're not assigned, or their card is already out."
        elif weapons[0]["card_personnel_id"]:
            message = f"{card_holder(weapons[0])} already has this weapon's card. Turn it in first."
        else:
            message = "Assign the weapon to someone first."
        self.app.notify(message, severity="warning", markup=False)

    def _turn_in_cards(self, weapons: list) -> None:
        out = [w for w in weapons if w["card_personnel_id"]]
        if not out:
            self.app.notify("No weapons card is out for this.", severity="warning", markup=False)
            return
        if len(out) == 1:
            message = (
                f"Turn in the weapons card for {_weapon_names(out)}, issued to "
                f"{card_holder(out[0])} on {out[0]['card_issued_at']}?"
            )
        else:
            message = f"Turn in {len(out)} weapons cards?"

        def turn_in(confirmed: bool) -> None:
            if not confirmed:
                return
            outdated = 0
            for w in out:
                try:
                    db.turn_in_weapon_card(self.app.conn, w["id"], w["card_personnel_id"])
                except db.OutdatedError:
                    outdated += 1
            if outdated:
                self.app.notify(
                    f"Changed by someone else meanwhile, so left as is: {outdated}.",
                    severity="warning", timeout=15, markup=False,
                )  # fmt: skip
            self._finish()

        self.app.push_screen(ConfirmModal(escape(message), "&Turn In"), turn_in)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._finish()

    def _finish(self) -> None:
        """Clear the ticks, as the rows stay in the list, and show the change."""
        self.query_one("#mal_table", CheckableDataTable).set_checked(set())
        self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
