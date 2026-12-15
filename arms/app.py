"""ARMS - Arms Room Management System. Textual TUI entry point."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from textual.app import App

from arms import backup, db
from arms.screens.bootstrap import BootstrapScreen
from arms.screens.dashboard import DashboardScreen
from arms.screens.login import LoginScreen


class ArmsApp(App):
    """Main application. Holds the DB connection and the logged-in user."""

    CSS_PATH = "app.tcss"
    TITLE = "ARMS - Arms Room Management System"

    def __init__(self, db_path: Path | str = db.DEFAULT_DB_PATH):
        super().__init__()
        self.db_path = Path(db_path).absolute()
        # Before connecting, because connect() may upgrade the schema. If it
        # fails, login() tries again and can tell the user.
        try:
            backup.auto_backup(self.db_path)
        except backup.BackupError:
            pass
        self.conn = db.connect(db_path)
        self.current_user: dict | None = None

    def on_mount(self) -> None:
        if db.has_any_users(self.conn):
            self.push_screen(LoginScreen())
        else:
            self.push_screen(BootstrapScreen())

    def login(self, user_row) -> None:
        self.current_user = dict(user_row)
        self.switch_screen(DashboardScreen())
        # Also here, since ARMS may be left running for days.
        try:
            backup.auto_backup(self.db_path)
        except backup.BackupError as exc:
            self.notify(
                str(exc), title="No automatic backup today", severity="warning", timeout=15, markup=False
            )

    def logout(self) -> None:
        self.current_user = None
        self.switch_screen(LoginScreen())


def main() -> None:
    parser = argparse.ArgumentParser(description="ARMS - Arms Room Management System")
    parser.add_argument(
        "--db-path",
        default=os.environ.get("ARMS_DB_PATH", db.DEFAULT_DB_PATH),
        help="Path to the SQLite database file (default: %(default)s, or $ARMS_DB_PATH)",
    )
    args = parser.parse_args()
    ArmsApp(db_path=args.db_path).run()


if __name__ == "__main__":
    main()
