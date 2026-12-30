"""Personnel roster screen: list, quick-add, edit, (de)activate, merge, and
issue or turn in weapons cards (DA 3749).

A card belongs to a person and a weapon. It usually goes to who the weapon is
assigned to on the MAL, but several people can have one for the same weapon.
PrintCardLogModal prints blank pages to log cards on by hand.
"""

from __future__ import annotations

import re

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Input, Label, Select, Static

from arms import card_log, db
from arms.button import Button
from arms.screens.armorers import ConfirmModal
from arms.screens.print_modal import PrintModal
from arms.selectable import CheckableDataTable, show_count
from arms.sortable import FilterInput, SortableDataTable

# Ranks are conventionally written in all-caps, 2-4 characters, sometimes
# with a digit (1LT, CPT, WO1, SSG, ...), which is enough to tell a leading
# rank token apart from a name typed in normal/title case. This is a
# heuristic, not a fixed rank list - "AL SMITH" would misparse as rank "AL",
# name "SMITH", but ranks aren't typed in all-caps by convention either, so
# that's an accepted edge case rather than something worth a lookup table for.
_RANK_PREFIX = re.compile(r"^([A-Z0-9]{2,4})\s+(\S.*)$")


def parse_rank_and_name(text: str) -> tuple[str, str]:
    """Split 'CPT Smith' into ('CPT', 'Smith'). If no all-caps rank-looking
    prefix is found, returns ('', text) - the whole input is the name."""
    text = text.strip()
    match = _RANK_PREFIX.match(text)
    if match and any(c.isalpha() for c in match.group(1)):
        return match.group(1), match.group(2).strip()
    return "", text


def format_personnel_display(full_name: str, rank: str, section: str) -> str:
    """'Rank Name (Section)', gracefully dropping whichever part is blank -
    used anywhere personnel show up outside the Personnel screen's own table
    (which already breaks rank/section into their own columns)."""
    display = f"{rank} {full_name}".strip() if rank else full_name
    if section:
        display += f" ({section})"
    return display


class AddPersonnelModal(ModalScreen[bool]):
    """Full name is the only required field, so this stays fast to use mid sign-out."""

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Personnel", classes="stats")
            yield Input(placeholder="Full name", id="full_name")
            yield Input(placeholder="Rank (optional)", id="rank")
            yield Input(placeholder="Section (optional)", id="section")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Add", variant="primary", id="add")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        full_name = self.query_one("#full_name", Input).value.strip()
        rank = self.query_one("#rank", Input).value.strip()
        section = self.query_one("#section", Input).value.strip()
        error = self.query_one("#error", Label)

        if not full_name:
            error.update("Full name is required.")
            return

        db.create_personnel(self.app.conn, full_name, rank, section)
        self.dismiss(True)


class EditPersonnelModal(ModalScreen[bool]):
    def __init__(self, personnel_row) -> None:
        super().__init__()
        self.personnel_row = personnel_row

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(f"Edit Personnel - {self.personnel_row['full_name']}", classes="stats")
            yield Input(value=self.personnel_row["full_name"], placeholder="Full name", id="full_name")
            yield Input(value=self.personnel_row["rank"] or "", placeholder="Rank", id="rank")
            yield Input(value=self.personnel_row["section"] or "", placeholder="Section", id="section")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Save", variant="primary", id="save")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        full_name = self.query_one("#full_name", Input).value.strip()
        rank = self.query_one("#rank", Input).value.strip()
        section = self.query_one("#section", Input).value.strip()
        error = self.query_one("#error", Label)

        if not full_name:
            error.update("Full name is required.")
            return

        db.update_personnel(self.app.conn, self.personnel_row["id"], full_name, rank, section)
        self.dismiss(True)


class MergePersonnelModal(ModalScreen[bool]):
    """Merge the selected (duplicate) person into another one: their history,
    MAL assignments and weapons cards move over, then the duplicate is deleted."""

    def __init__(self, personnel_row) -> None:
        super().__init__()
        self.personnel_row = personnel_row

    def _label(self, p) -> str:
        # ID included - the whole point is telling apart identical names.
        label = f"#{p['id']} " + format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or "")
        return label if p["active"] else label + " [inactive]"

    def compose(self) -> ComposeResult:
        conn = self.app.conn
        signouts, mal = db.personnel_usage(conn, self.personnel_row["id"])
        cards = db.count_weapon_cards(conn, self.personnel_row["id"])
        others = [
            (self._label(p), p["id"])
            for p in db.list_personnel(conn, active_only=False)
            if p["id"] != self.personnel_row["id"]
        ]
        with Vertical(classes="form-box"):
            yield Static(
                f"Merge {self._label(self.personnel_row)} into another person.\n"
                f"Their {signouts} sign-out record(s), {mal} MAL assignment(s) and "
                f"{cards} weapons card(s) move to the person you pick, any blank rank/section there is "
                "filled in from this record, and this record is deleted.",
                classes="stats", markup=False,
            )
            yield Select(others, id="merge_target", prompt="Merge into...")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Merge", variant="error", id="merge")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        select = self.query_one("#merge_target", Select)
        if select.is_blank():
            self.query_one("#error", Label).update("Pick who to merge into.")
            return
        db.merge_personnel(self.app.conn, self.personnel_row["id"], select.value)
        self.dismiss(True)


def _person_name(p) -> str:
    return format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or "")


def _weapon_name(w) -> str:
    return f"{w['stock_number']} / {w['serial_number']}"


class IssueCardModal(ModalScreen[bool]):
    """Starts with the weapon assigned to the person, but offers every weapon
    they don't have a card for yet."""

    def __init__(self, personnel_row) -> None:
        super().__init__()
        self.personnel_row = personnel_row
        self._weapons: dict = {}

    def compose(self) -> ComposeResult:
        person_id = self.personnel_row["id"]
        held = {c["weapon_id"] for c in db.list_weapon_cards(self.app.conn) if c["personnel_id"] == person_id}
        weapons = [w for w in db.list_weapons_with_mal(self.app.conn) if w["id"] not in held]
        weapons.sort(key=lambda w: w["assigned_personnel_id"] != person_id)  # theirs first
        self._weapons = {w["id"]: w for w in weapons}
        options = [(escape(self._label(w)), w["id"]) for w in weapons]
        default = Select.NULL
        if weapons and weapons[0]["assigned_personnel_id"] == person_id:
            default = weapons[0]["id"]

        heading = f"Issue Weapons Card to {_person_name(self.personnel_row)}"
        if held:
            heading += f"\nAlready has {len(held)} for other weapons."
        with VerticalScroll(classes="form-box dialog"):
            yield Static(heading, classes="stats", markup=False)
            yield Select(options, value=default, id="card_weapon", prompt="Select weapon")
            yield Input(db.now_str(), placeholder="Issued on (YYYY-MM-DD)", id="issued_at")
            yield Label("", id="error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Issue", variant="primary", id="issue")
                yield Button("&Cancel", id="cancel")

    def _label(self, weapon) -> str:
        label = f"{_weapon_name(weapon)} - {weapon['nomenclature']}"
        if weapon["assigned_personnel_id"] == self.personnel_row["id"]:
            return f"{label} (assigned)"
        other = self._assigned_to_other(weapon)
        return f"{label} (assigned to {other})" if other else label

    def _assigned_to_other(self, weapon) -> str:
        """Who else the weapon is assigned to, or ""."""
        if weapon["assigned_personnel_id"] in (None, self.personnel_row["id"]):
            return ""
        return format_personnel_display(
            weapon["personnel_name"], weapon["personnel_rank"] or "", weapon["personnel_section"] or ""
        )

    def on_select_changed(self, event: Select.Changed) -> None:
        other = "" if event.select.is_blank() else self._assigned_to_other(self._weapons[event.value])
        self.query_one("#error", Label).update(f"Assigned to {other}." if other else "")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        select = self.query_one("#card_weapon", Select)
        error = self.query_one("#error", Label)
        if select.is_blank():
            error.update("Select a weapon.")
            return
        issued_at = db.parse_date(self.query_one("#issued_at", Input).value)
        if issued_at is None:
            error.update("Enter the date as YYYY-MM-DD.")
            return
        # As it is now: another account may have reassigned it meanwhile.
        weapon = next(
            (w for w in db.list_weapons_with_mal(self.app.conn) if w["id"] == select.value),
            self._weapons[select.value],
        )
        other = self._assigned_to_other(weapon)
        if not other:
            self._issue(weapon, issued_at)
            return
        self.app.push_screen(
            ConfirmModal(
                escape(
                    f"{_weapon_name(weapon)} is assigned to {other} on the MAL. "
                    f"Issue a card for it to {_person_name(self.personnel_row)} anyway?"
                ),
                "&Issue Anyway",
            ),
            lambda confirmed: self._issue(weapon, issued_at) if confirmed else None,
        )

    def _issue(self, weapon, issued_at: str) -> None:
        person = _person_name(self.personnel_row)
        try:
            db.issue_weapon_card(self.app.conn, weapon["id"], self.personnel_row["id"], issued_at)
        except db.OutdatedError:
            self.app.notify(
                f"Not issued: {person} or {_weapon_name(weapon)} was changed by someone else meanwhile.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        else:
            self.app.notify(f"Card for {_weapon_name(weapon)} issued to {person}.", markup=False)
        self.dismiss(True)


class TurnInCardsModal(ModalScreen[bool]):
    def __init__(self, personnel_row, cards: list) -> None:
        super().__init__()
        self.personnel_row = personnel_row
        self.cards = {c["weapon_id"]: c for c in cards}

    def compose(self) -> ComposeResult:
        text = f"Turn In Weapons Card - {_person_name(self.personnel_row)}"
        if len(self.cards) > 1:
            text += "\nSpace selects several."
        with VerticalScroll(classes="form-box dialog"):
            yield Static(text, classes="stats", markup=False)
            yield CheckableDataTable(id="cards_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("&Turn In", variant="primary", id="turn_in")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        table = self.query_one("#cards_table", CheckableDataTable)
        table.add_columns("Sel", "Stock #", "Serial", "Issued")
        table.load_rows(
            (("", c["stock_number"], c["serial_number"], c["issued_at"]), str(weapon_id), "")
            for weapon_id, c in self.cards.items()
        )
        table.focus()

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        show_count(self.query_one("#turn_in", Button), "&Turn In", len(event.data_table.checked))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        done, outdated = [], []
        for weapon_id in self.query_one("#cards_table", CheckableDataTable).selected_ids():
            try:
                db.turn_in_weapon_card(self.app.conn, weapon_id, self.personnel_row["id"])
                done.append(_weapon_name(self.cards[weapon_id]))
            except db.OutdatedError:
                outdated.append(_weapon_name(self.cards[weapon_id]))
        if done:
            self.app.notify(f"Turned in: {', '.join(done)}.", markup=False)
        if outdated:
            self.app.notify(
                f"Changed by someone else meanwhile, so left as is: {', '.join(outdated)}.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        self.dismiss(True)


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


class PersonnelScreen(Screen):
    """Active and inactive people are in separate tables, one shown at a time."""

    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self) -> None:
        super().__init__()
        self._show_inactive = False

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Active personnel", id="personnel_title")
            for table_id in ("personnel_table", "inactive_table"):
                yield FilterInput(table_id, "Filter by name, rank, section, or card...")
                yield SortableDataTable(id=table_id, cursor_type="row")
            with Horizontal(classes="actions compact"):
                yield Button("&Add", id="add", variant="primary")
                yield Button("&Edit", id="edit")
                yield Button("&Issue Card...", id="issue_card")
                yield Button("&Turn In Card...", id="turn_in_card")
                yield Button("Card &Log...", id="card_log")
            # Second row: more than these run off an 80-column terminal.
            with Horizontal(classes="actions compact"):
                yield Button("&Deactivate", id="toggle")
                yield Button("&Merge Into...", id="merge", variant="warning")
                yield Button("&Show Inactive", id="show_inactive")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        for table in self.query(SortableDataTable):
            table.add_columns("ID", "Name", "Rank", "Section", "Weapons Cards")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _table(self) -> SortableDataTable:
        """The table being shown."""
        table_id = "inactive_table" if self._show_inactive else "personnel_table"
        return self.query_one(f"#{table_id}", SortableDataTable)

    def _reload(self) -> None:
        cursor_keys = {}
        for table in self.query(SortableDataTable):
            if table.row_count:
                cursor_keys[table], _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        cards: dict[int, list] = {}
        for card in db.list_weapon_cards(self.app.conn):
            cards.setdefault(card["personnel_id"], []).append(card)
        active, inactive = [], []
        for p in db.list_personnel(self.app.conn, active_only=False):
            held = cards.get(p["id"], [])
            stock_numbers = ", ".join(c["stock_number"] or c["serial_number"] for c in held)
            cells = (str(p["id"]), p["full_name"], p["rank"] or "", p["section"] or "", stock_numbers)
            search = " ".join((*cells[1:], *(c["serial_number"] for c in held)))
            (active if p["active"] else inactive).append((cells, str(p["id"]), search))
        self.query_one("#personnel_table", SortableDataTable).load_rows(active)
        self.query_one("#inactive_table", SortableDataTable).load_rows(inactive)
        for table, key in cursor_keys.items():
            if key in table.rows:
                table.move_cursor(row=table.get_row_index(key))

        shown = self._table()
        for table in self.query(SortableDataTable):
            table.display = table is shown
        for filter_input in self.query(FilterInput):
            filter_input.display = filter_input.table_id == shown.id
        self.query_one("#personnel_title", Static).update(
            "Inactive personnel" if self._show_inactive else "Active personnel"
        )
        self.query_one("#toggle", Button).label = (
            "&Reactivate" if self._show_inactive else "&Deactivate"
        )
        self.query_one("#show_inactive", Button).label = (
            f"&Show Active ({len(active)})" if self._show_inactive
            else f"&Show Inactive ({len(inactive)})"
        )
        # Turning in stays possible: people deactivated in 1.10.0 can still have cards.
        self.query_one("#issue_card", Button).disabled = self._show_inactive

    def _selected_personnel(self):
        table = self._table()
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_personnel(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddPersonnelModal(), self._on_modal_result)
        elif event.button.id == "edit":
            person = self._selected_personnel()
            if person is not None:
                self.app.push_screen(EditPersonnelModal(person), self._on_modal_result)
        elif event.button.id == "issue_card":
            person = self._selected_personnel()
            if person is not None:
                self.app.push_screen(IssueCardModal(person), self._on_modal_result)
        elif event.button.id == "turn_in_card":
            person = self._selected_personnel()
            if person is None:
                return
            cards = [c for c in db.list_weapon_cards(self.app.conn) if c["personnel_id"] == person["id"]]
            if cards:
                self.app.push_screen(TurnInCardsModal(person, cards), self._on_modal_result)
            else:
                self.app.notify(f"{_person_name(person)} has no weapons card.", severity="warning", markup=False)
        elif event.button.id == "card_log":
            self.app.push_screen(PrintCardLogModal())
        elif event.button.id == "toggle":
            person = self._selected_personnel()
            if person is not None:
                # What the button says, even if another account has just
                # changed this person.
                try:
                    unassigned = db.set_personnel_active(
                        self.app.conn, person["id"], self._show_inactive
                    )
                except db.OutdatedError:
                    self._reload()
                    cards = db.count_weapon_cards(self.app.conn, person["id"])
                    self.app.notify(
                        f"{_person_name(person)} still has {cards} weapons card{'s' if cards != 1 else ''}. "
                        "Turn in all of them before making them inactive.",
                        severity="warning", timeout=15, markup=False,
                    )  # fmt: skip
                    return
                self._reload()
                state = "active" if self._show_inactive else "inactive"
                message = f"{person['full_name']} is now {state}."
                if unassigned:
                    weapons = "1 weapon" if unassigned == 1 else f"{unassigned} weapons"
                    message += f" Unassigned from {weapons} on the MAL."
                self.app.notify(message, markup=False)
        elif event.button.id == "show_inactive":
            self._show_inactive = not self._show_inactive
            self._reload()
        elif event.button.id == "merge":
            person = self._selected_personnel()
            if person is not None:
                self.app.push_screen(MergePersonnelModal(person), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
