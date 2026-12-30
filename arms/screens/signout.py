"""Sign-out screen: sign a weapon out to a person."""

from __future__ import annotations

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual import events
from textual.widgets import DataTable, Footer, Header, Input, Label, OptionList, Select, Static
from textual.widgets.option_list import Option

from arms import db
from arms.button import Button
from arms.screens.personnel import format_personnel_display, parse_rank_and_name
from arms.sortable import FilterInput, SortableDataTable


class SignOutScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Select a weapon below, then fill in the sign-out details.", classes="stats")
            yield FilterInput("weapons_table", "Filter by stock #, serial, or nomenclature...")
            yield SortableDataTable(id="weapons_table", cursor_type="row")
            with Vertical(classes="form-box"):
                yield Select([], id="personnel", prompt="Select personnel")
                yield Input(placeholder="New Personnel... (e.g. CPT Smith)", id="new_personnel")
                # Existing personnel matching what's typed above - hidden
                # until there's at least one match (small-terminal room).
                yield OptionList(id="personnel_suggestions")
                yield Input(placeholder="Signed out on (YYYY-MM-DD)", id="signed_out_at")
                yield Input(placeholder="Expected return (optional, YYYY-MM-DD)", id="expected_return")
                yield Input(placeholder="Condition at sign-out (e.g. serviceable)", id="condition_out")
                yield Input(placeholder="Notes (optional)", id="notes")
                # Hidden unless it applies, to save room.
                yield Label("Warning: no weapons card on record for this weapon.", id="card_warning")
                yield Label("", id="error", classes="error")
                with Horizontal(classes="actions"):
                    yield Button("&Sign Out", id="signout", variant="primary")
                    yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#weapons_table", DataTable)
        table.add_columns("Stock #", "Serial", "Nomenclature", "Last Signed Out", "Optic")
        self.query_one("#signed_out_at", Input).value = db.now_str()
        self.query_one("#personnel_suggestions", OptionList).display = False
        # Personnel options must exist before _reload_weapons() tries to
        # pre-select one of them via _apply_mal_default().
        self._reload_personnel()
        self._reload_weapons()

    def on_screen_resume(self) -> None:
        self._reload_personnel()
        self._reload_weapons()

    def _reload_weapons(self) -> None:
        table = self.query_one("#weapons_table", SortableDataTable)
        optics: dict[int, list[str]] = {}
        for o in db.list_optics(self.app.conn):
            optics.setdefault(o["assigned_item_id"], []).append(f"{o['optic_type']} {o['serial_number']}")
        table.load_rows(
            (
                (
                    weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"],
                    # Date only - legacy rows may still carry a time component.
                    (weapon["last_signout_at"] or "")[:10],
                    escape(", ".join(optics.get(weapon["id"], []))),
                ),
                str(weapon["id"]),
                " ".join((weapon["stock_number"], weapon["serial_number"], weapon["nomenclature"])),
            )
            for weapon in db.list_weapons_with_last_activity(self.app.conn, status="in_arms_room")
        )
        # Explicit call, not just reliance on RowHighlighted - that message is
        # posted asynchronously and isn't guaranteed to arrive right after
        # clear()/add_row() (see CLAUDE.md's "Known layout gotcha" #3).
        # force: _reload_personnel() just reset the Select's options, so the
        # default must be re-applied even if the same weapon is still selected.
        self._apply_mal_default(self._selected_weapon(), force=True)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "weapons_table":
            return
        # The cursor's *current* row, not event.row_key - a filter rebuild
        # can queue several RowHighlighted messages (row 0 after clear(),
        # then the restored cursor row), and acting on a stale one would
        # briefly apply the wrong weapon's MAL default.
        self._apply_mal_default(self._selected_weapon())

    def on_sortable_data_table_sorted(self, event: SortableDataTable.Sorted) -> None:
        if event.data_table.id == "weapons_table":
            # Re-sync the auto-fill to whichever weapon the cursor now sits
            # on - sorting (by click or by the keyboard bindings) can move a
            # different weapon under it.
            self._apply_mal_default(self._selected_weapon())

    def on_sortable_data_table_filtered(self, event: SortableDataTable.Filtered) -> None:
        if event.data_table.id == "weapons_table":
            self._apply_mal_default(self._selected_weapon())

    def _apply_mal_default(self, weapon, force: bool = False) -> None:
        """Pre-fill the personnel Select with the MAL-assigned person for the
        selected weapon, or clear it if there isn't one. Setting .value also
        fires on_select_changed, which locks/clears New Personnel... for us -
        no separate locking logic needed here. The active check avoids
        Select.value raising InvalidSelectValueError when the assigned person
        was later deactivated and so is missing from the Select's own options
        (db.list_personnel defaults to active_only=True).

        Skipped when the weapon under the cursor hasn't changed since the
        last call (unless force) - typing in the filter box rebuilds the
        table on every keystroke, and re-applying each time would wipe out a
        personnel pick the armorer made by hand for that same weapon."""
        weapon_id = weapon["id"] if weapon else None
        if not force and weapon_id == getattr(self, "_mal_weapon_id", object()):
            return
        self._mal_weapon_id = weapon_id
        self._select_assignee(weapon)
        # Not left to on_select_changed: the next weapon's assignee may be the same.
        self._update_card_warning()

    def _select_assignee(self, weapon) -> None:
        select = self.query_one("#personnel", Select)
        personnel_id = weapon["assigned_personnel_id"] if weapon else None
        if personnel_id:
            person = db.get_personnel(self.app.conn, personnel_id)
            if person is not None and person["active"]:
                select.value = personnel_id
                return
        select.clear()

    def _update_card_warning(self) -> None:
        """Only a warning, above the button: a dialog would reset the form
        when it closes (on_screen_resume), and slow down signing out several."""
        select = self.query_one("#personnel", Select)
        typed = self.query_one("#new_personnel", Input).value.strip()
        weapon = self._selected_weapon()
        show = False
        if weapon is not None:
            if typed:
                person = self._find_existing_personnel(typed)
                # While there are suggestions, it may not be a new person.
                if person or not self.query_one("#personnel_suggestions", OptionList).display:
                    show = db.lacks_weapon_card(self.app.conn, weapon["id"], person["id"] if person else None)
            elif not select.is_blank():
                show = db.lacks_weapon_card(self.app.conn, weapon["id"], select.value)
        self.query_one("#card_warning", Label).display = show

    def _reload_personnel(self) -> None:
        select = self.query_one("#personnel", Select)
        # Active only: suggestions feed the Select, which only holds active
        # personnel (an id outside its options raises InvalidSelectValueError).
        self._personnel = list(db.list_personnel(self.app.conn))
        options = [
            (format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or ""), p["id"])
            for p in self._personnel
        ]
        select.set_options(options)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "new_personnel":
            self._update_suggestions(event.value)
            self._update_card_warning()

    def _update_suggestions(self, text: str) -> None:
        """Show existing personnel whose rank/name/section contain every
        typed word (case-insensitive), so "cpt smi" finds "CPT Smith"."""
        suggestions = self.query_one("#personnel_suggestions", OptionList)
        words = text.lower().split()
        suggestions.clear_options()
        matches = []
        if words:
            for p in self._personnel:
                display = format_personnel_display(p["full_name"], p["rank"] or "", p["section"] or "")
                if all(w in display.lower() for w in words):
                    matches.append(Option(display, id=str(p["id"])))
        suggestions.add_options(matches)
        suggestions.display = bool(matches)

    def on_key(self, event: events.Key) -> None:
        # Down from New Personnel... drops into the suggestion list; Up from
        # its first entry goes back to typing.
        focused = self.focused
        suggestions = self.query_one("#personnel_suggestions", OptionList)
        if not suggestions.display:
            return
        if event.key == "down" and focused is self.query_one("#new_personnel", Input):
            suggestions.focus()
            suggestions.highlighted = 0
            event.stop()
            event.prevent_default()
        elif event.key == "up" and focused is suggestions and suggestions.highlighted in (0, None):
            self.query_one("#new_personnel", Input).focus()
            event.stop()
            event.prevent_default()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "personnel_suggestions":
            return
        # Picking a suggestion selects that existing person in the dropdown
        # (which in turn locks/clears New Personnel... via on_select_changed)
        # instead of creating a duplicate record.
        self.query_one("#personnel", Select).value = int(event.option.id)
        self.query_one("#new_personnel", Input).value = ""
        event.option_list.display = False
        self.query_one("#signout", Button).focus()

    def _find_existing_personnel(self, text: str):
        """An active person whose "Rank Name" matches the typed text exactly
        (ignoring case and extra spaces), so typing out someone already on
        the roster reuses them. Compared as whole text rather than via
        parse_rank_and_name(), which only spots an all-caps rank."""
        typed = " ".join(text.lower().split())
        for p in self._personnel:
            if " ".join(f"{p['rank'] or ''} {p['full_name']}".lower().split()) == typed:
                return p
        return None

    def _selected_weapon(self):
        table = self.query_one("#weapons_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_weapon(self.app.conn, int(row_key.value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "signout":
            self._do_signout()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "new_personnel":
            self._do_signout()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "personnel":
            return
        new_personnel = self.query_one("#new_personnel", Input)
        # Select.BLANK (a leftover legacy sentinel equal to False) only
        # covers the pristine never-touched state - after an explicit
        # .clear() (or picking the blank prompt again) the value becomes
        # Select.NULL instead, which doesn't equal BLANK. is_blank checks
        # against NULL and is the one reliable way to ask "nothing picked".
        picked_existing = not event.select.is_blank()
        new_personnel.disabled = picked_existing
        if picked_existing:
            # Locked, not just visually disabled - clear it so stale text
            # can't end up used if the dropdown gets reset back to blank
            # later without the field being re-typed.
            new_personnel.value = ""
        self._update_card_warning()

    def _do_signout(self) -> None:
        error = self.query_one("#error", Label)
        weapon = self._selected_weapon()
        if weapon is None:
            error.update("Select a weapon to sign out.")
            return

        signed_out_at = self.query_one("#signed_out_at", Input).value.strip() or db.now_str()
        expected_return = self.query_one("#expected_return", Input).value.strip() or None
        if expected_return is not None:
            expected_return = db.parse_date(expected_return)
            if expected_return is None:
                error.update("Expected return must be a date, like 2026-12-19.")
                return
            if expected_return < (db.parse_date(signed_out_at) or ""):
                error.update("Expected return is before the sign-out date.")
                return

        # Signed out or sent to maintenance meanwhile, by ARMS on another account.
        current = db.get_weapon(self.app.conn, weapon["id"])
        if current is None or current["status"] != "in_arms_room":
            self._report_outdated(weapon)
            return

        # Validate all of the above before creating anything - otherwise a
        # sign-out that fails this check would still leave behind a newly
        # created personnel record with no sign-out to show for it.
        new_personnel_text = self.query_one("#new_personnel", Input).value.strip()
        if new_personnel_text:
            existing = self._find_existing_personnel(new_personnel_text)
            if existing is not None:
                personnel_id = existing["id"]
            else:
                rank, full_name = parse_rank_and_name(new_personnel_text)
                personnel_id = db.create_personnel(self.app.conn, full_name, rank, "")
        else:
            select = self.query_one("#personnel", Select)
            if select.is_blank():
                error.update("Select personnel, or type a name under New Personnel...")
                return
            personnel_id = select.value

        condition_out = self.query_one("#condition_out", Input).value.strip()
        notes = self.query_one("#notes", Input).value.strip()

        try:
            signout_id = db.open_signout(
                self.app.conn, weapon["id"], personnel_id, self.app.current_user["id"], signed_out_at,
                expected_return, condition_out, notes,
            )
        except db.OutdatedError:  # in the instant since the check above
            self._report_outdated(weapon)
            return
        # Stay on this screen so several weapons can be signed out in a row.
        # Date, expected return and condition are left as typed (usually the
        # same across a batch); the per-person/per-weapon fields are cleared.
        person = db.get_personnel(self.app.conn, personnel_id)
        who = format_personnel_display(person["full_name"], person["rank"] or "", person["section"] or "")
        stock = weapon["stock_number"] or weapon["serial_number"]
        optics = db.describe_signout_optics(db.get_signout(self.app.conn, signout_id)["optics"])
        with_optics = f" with {optics}" if optics else ""
        message = f"Signed out {stock} ({weapon['serial_number']}){with_optics} to {who}."
        # Again, as the one above the button may have been scrolled out of view.
        if db.lacks_weapon_card(self.app.conn, weapon["id"], personnel_id):
            self.app.notify(
                f"{message} ARMS has no record of their weapons card for it.",
                severity="warning", timeout=15, markup=False,
            )  # fmt: skip
        else:
            self.app.notify(message, markup=False)
        error.update("")
        self.query_one("#new_personnel", Input).value = ""
        self.query_one("#notes", Input).value = ""
        # Personnel first: a New Personnel... entry must be in the Select's
        # options before _reload_weapons() re-applies the MAL default.
        self._reload_personnel()
        self._reload_weapons()
        self.query_one("#weapons_table", DataTable).focus()

    def _report_outdated(self, weapon) -> None:
        self.app.notify(
            f"{weapon['stock_number']} ({weapon['serial_number']}) was not signed out: it's no longer in "
            "the arms room. The list is up to date now.",
            severity="warning", timeout=15, markup=False,
        )  # fmt: skip
        self._reload_personnel()
        self._reload_weapons()

    def action_go_back(self) -> None:
        self.app.pop_screen()
