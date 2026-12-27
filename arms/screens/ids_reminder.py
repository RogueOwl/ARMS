"""Reminder after login to do the monthly test of the IDS (alarm system)."""

from __future__ import annotations

from datetime import datetime

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from arms import db
from arms.button import Button


class IDSReminderModal(ModalScreen[None]):
    BINDINGS = [("escape", "snooze", "Snooze")]

    def __init__(self) -> None:
        super().__init__()
        # Kept, in case the dialog is still open when the next month starts.
        self.today = db.now_str()

    def compose(self) -> ComposeResult:
        month = datetime.strptime(self.today, "%Y-%m-%d").strftime("%B %Y")
        with Vertical(classes="form-box"):
            yield Static(
                f"[b]Monthly IDS test[/b]\n\n"
                f"The IDS (alarm system) needs to be tested for {month}.\n\n"
                "Snooze reminds you again tomorrow. Dismiss ends the reminder "
                "for all armorers until next month.",
                classes="stats",
            )
            with Horizontal(classes="actions"):
                # First, so that it has the focus: a stray Enter does no harm.
                yield Button("&Snooze", id="snooze", variant="primary")
                yield Button("&Dismiss", id="dismiss")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "dismiss":
            db.dismiss_ids_test(self.app.conn, self.today)
            self.dismiss()
        else:
            self.action_snooze()

    def action_snooze(self) -> None:
        db.snooze_ids_test(self.app.conn, self.app.current_user["id"], self.today)
        self.dismiss()
