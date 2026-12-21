"""Backups screen: list the automatic backups and make one by hand."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Static

from arms import backup, system
from arms.button import Button
from arms.sortable import SortableDataTable


class BackupsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                f"ARMS backs itself up once a day and keeps the last {backup.AUTO_KEEP}. Those are on "
                "this computer, so also back up to a USB drive now and then.",
                classes="stats",
            )
            yield SortableDataTable(id="backups_table", cursor_type="row")
            yield Label("Back up to folder:")
            yield Input(str(backup.backup_dir(self.app.db_path)), id="folder")
            # markup=False: shows file paths.
            yield Label("", id="backup_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("Back Up &Now", id="backup_now", variant="primary")
                if system.is_dedicated():
                    yield Button("To &USB...", id="usb_backup")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#backups_table", DataTable)
        table.add_columns("Taken", "Type", "Size", "File")
        self._reload()
        self.query_one("#backup_now", Button).focus()

    def _reload(self) -> None:
        rows = []
        for path in backup.list_backups(backup.backup_dir(self.app.db_path)):
            try:
                info = path.stat()
            except OSError:
                continue  # deleted since it was listed
            cells = (
                f"{datetime.fromtimestamp(info.st_mtime):%Y-%m-%d %H:%M}",
                "Automatic" if backup.is_automatic(path) else "Manual",
                f"{info.st_size / 1024:,.0f} KB",
                escape(path.name),
            )
            rows.append((cells, path.name, path.name))
        self.query_one("#backups_table", SortableDataTable).load_rows(rows)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "backup_now":
            self._back_up()
        elif event.button.id == "usb_backup":
            from arms.screens.system import UsbBackupModal

            self.app.push_screen(UsbBackupModal())

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._back_up()

    def _back_up(self) -> None:
        error = self.query_one("#backup_error", Label)
        text = self.query_one("#folder", Input).value.strip()
        if not text:
            error.update("Enter a folder for the backup.")
            return
        try:
            path = backup.manual_backup(self.app.db_path, Path(text).expanduser().absolute())
        except (backup.BackupError, RuntimeError, ValueError) as exc:
            error.update(str(exc))
            return
        error.update("")
        self.app.notify(f"Backed up to {path}", markup=False)
        self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
