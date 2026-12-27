"""ARMS - Arms Room Management System. Textual TUI entry point."""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from textual import events
from textual.app import App
from textual.binding import Binding

from arms import backup, branding, console, db, storage
from arms.button import button_for_key
from arms.screens.bootstrap import BootstrapScreen
from arms.screens.dashboard import DashboardScreen
from arms.screens.ids_reminder import IDSReminderModal
from arms.screens.login import LoginScreen


_IDLE_WARNING = 30  # seconds before logging out


def _now() -> float:
    """Seconds, for measuring idle time. Unlike the date, setting the clock
    doesn't change it. Unlike time.monotonic(), it counts time in standby."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class ArmsApp(App):
    """Main application. Holds the DB connection and the logged-in user."""

    CSS_PATH = "app.tcss"
    TITLE = "ARMS - Arms Room Management System"
    # Only for the hint at the bottom of the screen; on_event() does the work.
    BINDINGS = [Binding("alt+letter", "explain_shortcuts", "Underlined button", key_display="Alt+letter")]

    def __init__(self, db_path: Path | str = db.DEFAULT_DB_PATH, notice: str | None = None):
        super().__init__()
        self.notice = notice
        self.db_path = Path(db_path).absolute()
        # Before connecting, because connect() may upgrade the schema. If it
        # fails, login() tries again and can tell the user.
        try:
            backup.auto_backup(self.db_path)
        except backup.BackupError:
            pass
        self.conn = db.connect(db_path)
        self.current_user: dict | None = None
        self.idle_minutes = 0  # 0: never log out; login() looks it up
        self._last_used = _now()
        self._idle_warned = False

    def on_mount(self) -> None:
        if db.has_any_users(self.conn):
            self.push_screen(LoginScreen())
        else:
            self.push_screen(BootstrapScreen())
        self.set_interval(1, self._check_idle)
        if self.notice:
            self.notify(self.notice, timeout=20, markup=False)

    def action_explain_shortcuts(self) -> None:
        self.notify("Hold Alt and press the underlined letter in a button to press it.")

    def login(self, user_row) -> None:
        self.current_user = dict(user_row)
        self.idle_minutes = db.get_idle_minutes(self.conn)
        self._last_used = _now()
        self.switch_screen(DashboardScreen())
        if db.ids_test_due(self.conn, self.current_user["id"]):
            self.push_screen(IDSReminderModal())
        # Also here, since ARMS may be left running for days.
        try:
            backup.auto_backup(self.db_path)
        except backup.BackupError as exc:
            self.notify(
                str(exc), title="No automatic backup today", severity="warning", timeout=15, markup=False
            )

    def logout(self, reason: str = "") -> None:
        self.current_user = None
        self._stop_idle_warning()
        # Textual's own empty screen is at the bottom, then the Dashboard.
        while len(self.screen_stack) > 2:
            self.pop_screen()
        self.switch_screen(LoginScreen(reason))

    # -- logging out when nobody is there --

    async def on_event(self, event: events.Event) -> None:
        # Every key and click gets here before the screen. Not mouse movements,
        # since a bumped desk shouldn't count.
        used = isinstance(event, (events.Key, events.MouseDown, events.MouseScrollDown, events.MouseScrollUp))
        if used and not event.is_forwarded and self.current_user is not None:
            warned = self._idle_warned
            self._check_idle()  # could be overdue, such as right after standby
            if self.current_user is None:
                return
            self._last_used = _now()
            if warned:
                # Only answers the warning. It could otherwise press a button.
                self._stop_idle_warning()
                return
        if isinstance(event, events.Key) and not event.is_forwarded and self.screen_stack:
            # Here, so that a text box doesn't type the letter first.
            button = button_for_key(self.screen, event)
            if button is not None:
                button.press()
                return
            if re.fullmatch(r"alt\+(shift\+)?\w", event.key):
                return  # no such button here, but not meant as text either
        await super().on_event(event)

    def _check_idle(self) -> None:
        if self.current_user is None or not self.idle_minutes:
            self._stop_idle_warning()
            return
        # Something is still running, such as an update or a backup.
        if any(not worker.is_finished for worker in self.workers) or any(
            getattr(screen, "must_stay_open", False) for screen in self.screen_stack
        ):
            self._last_used = _now()
        left = self.idle_minutes * 60 - (_now() - self._last_used)
        if left <= 0:
            minutes = "1 minute" if self.idle_minutes == 1 else f"{self.idle_minutes} minutes"
            self.logout(f"Logged out after {minutes} without use.")
        elif left > _IDLE_WARNING:
            self._stop_idle_warning()
        elif not self._idle_warned:
            self._idle_warned = True
            # Not a dialog: closing one makes the screen below it reload, which
            # would clear a form that's being filled in.
            self.notify(
                "Press any key to stay logged in.", title="Logging out soon", severity="warning",
                timeout=_IDLE_WARNING, markup=False,
            )  # fmt: skip

    def _stop_idle_warning(self) -> None:
        if self._idle_warned:
            self._idle_warned = False
            self.clear_notifications()


def main() -> None:
    parser = argparse.ArgumentParser(description="ARMS - Arms Room Management System")
    parser.add_argument(
        "--db-path",
        default=os.environ.get("ARMS_DB_PATH", db.DEFAULT_DB_PATH),
        help="Path to the SQLite database file (default: %(default)s, or $ARMS_DB_PATH)",
    )
    args = parser.parse_args()
    notice = None
    if Path(args.db_path) == db.DEFAULT_DB_PATH:
        try:
            notice = storage.prepare()
        except storage.StorageError as exc:
            sys.exit(f"error: {exc}")
    if branding.get_banner_path() == branding.DEFAULT_BANNER_PATH:
        storage.move_banner(branding.DEFAULT_BANNER_PATH)
    console.adapt_to_terminal()
    ArmsApp(db_path=args.db_path, notice=notice).run()


if __name__ == "__main__":
    main()
