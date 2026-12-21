"""Browsing folders for PDFs to import: on this computer (BrowseModal), or on
a USB drive or phone (UsbImportModal in screens/system.py, which uses the same
table and FolderBrowsing)."""

from __future__ import annotations

import getpass
from pathlib import Path

from rich.markup import escape

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import DataTable, Label, Static

from arms import documents
from arms.button import Button
from arms.selectable import CheckableDataTable, show_count

HELP = (
    "Enter opens a folder, Space ticks a PDF (in as many folders as you like), Backspace goes up."
)


class BrowserTable(CheckableDataTable):
    """Files and folders: Enter, or a click, opens a folder instead of ticking
    it, and folders can't be ticked. Backspace goes up a folder."""

    UP = ".."  # the key of the row that goes up

    BINDINGS = [Binding("backspace", "up", "Up a folder", show=False)]

    class Opened(Message):
        def __init__(self, key: str) -> None:
            self.key = key
            super().__init__()

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.folders: set[str] = set()

    def _toggle(self, row_index: int) -> None:
        key = self._row_key(row_index)
        if key in self.folders:
            self.post_message(self.Opened(key))
        else:
            super()._toggle(row_index)

    def set_checked(self, keys: set[str]) -> None:
        super().set_checked(set(keys) - self.folders)

    def action_up(self) -> None:
        if self.UP in self.folders:
            self.post_message(self.Opened(self.UP))

    def highlighted_key(self) -> str | None:
        return self._row_key(self.cursor_row) if self.row_count else None


class FolderBrowsing:
    """For dialogs with a BrowserTable #browse_files and an #import_pdfs button.
    They call _reset_browsing() first, and define _set_error(). Ticks are kept
    for every folder, as the table forgets those of rows it no longer shows."""

    def _reset_browsing(self) -> None:
        self._entries: dict[str, documents.Entry] = {}  # in the folder shown
        self._ticked: dict[str, documents.Entry] = {}  # in every folder

    def _fill(self, entries: list[documents.Entry], can_go_up: bool, highlight: str | None = None) -> None:
        """Show a folder's entries, landing on the one with key highlight (the
        folder just left) if it's there."""
        table = self.query_one("#browse_files", BrowserTable)
        self._entries = {entry.key: entry for entry in entries}
        rows = [(("", "../  (up a folder)", ""), BrowserTable.UP, "..")] if can_go_up else []
        for entry in entries:
            size = "" if entry.is_folder else f"{max(entry.size / 1024, 1):,.0f} KB"
            rows.append((("", escape(entry.name + ("/" if entry.is_folder else "")), size), entry.key, entry.name))
        table.folders = {key for key, entry in self._entries.items() if entry.is_folder}
        if can_go_up:
            table.folders.add(BrowserTable.UP)
        table.checked = {key for key in self._ticked if key in self._entries}
        table.load_rows(rows)
        keys = [key for _, key, _ in rows]
        if highlight in keys:
            table.move_cursor(row=keys.index(highlight))
        table.focus()
        if not entries:
            self._set_error("There are no folders or PDFs here.")

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        # The ticks shown are this folder's; those in other folders stay.
        here = {key for key, entry in self._entries.items() if not entry.is_folder}
        self._ticked = {key: entry for key, entry in self._ticked.items() if key not in here}
        self._ticked.update({key: self._entries[key] for key in event.data_table.checked if key in self._entries})
        self._update_count()

    def _update_count(self) -> None:
        show_count(self.query_one("#import_pdfs", Button), "&Import", len(self._ticked))

    def _chosen(self) -> list[documents.Entry]:
        """The ticked PDFs, or if there are none, the highlighted one."""
        if self._ticked:
            return list(self._ticked.values())
        entry = self._entries.get(self.query_one("#browse_files", BrowserTable).highlighted_key())
        return [entry] if entry is not None and not entry.is_folder else []


def start_folder() -> Path:
    """Where drives are mounted, if there are any, or else the home folder."""
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = ""
    mine = [Path("/run/media") / user, Path("/media") / user] if user else []
    for folder in mine + [Path("/media"), Path("/mnt")]:
        try:
            if folder.is_dir() and any(not item.name.startswith(".") for item in folder.iterdir()):
                return folder
        except OSError:
            continue
    return Path.home()


class BrowseModal(FolderBrowsing, ModalScreen[bool]):
    """Imports PDFs from this computer's own folders, such as a USB drive
    mounted outside ARMS. Starts in `start`, or where drives are mounted."""

    def __init__(self, folder: Path, start: Path | None = None) -> None:
        super().__init__()
        self.folder = folder
        self.start = start
        self._here = Path("/")
        self._reset_browsing()

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight", id="file_browser"):
            yield Static(
                f"{HELP} Mount a USB drive first, as for any other program; it usually shows up "
                "in /media or /run/media.",
                classes="stats",
                markup=False,
            )
            yield Label("", id="browse_where", markup=False)
            yield BrowserTable(id="browse_files", cursor_type="row")
            yield Label("", id="browse_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Import", variant="primary", id="import_pdfs")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#browse_files", DataTable).add_columns("Sel", "Name", "Size")
        start = self.start or start_folder()
        if not self._open(start) and start != Path.home():
            self._open(Path.home())

    def _set_error(self, message: str) -> None:
        self.query_one("#browse_error", Label).update(message)

    def _open(self, path: Path, highlight: str | None = None) -> bool:
        try:
            entries = documents.list_folder(path)
        except documents.DocumentError as exc:
            self._set_error(str(exc))
            return False
        self._set_error("")
        self._here = path
        self.query_one("#browse_where", Label).update(str(path))
        self._fill(documents.folders_and_pdfs(entries), path != path.parent, highlight)
        return True

    def on_browser_table_opened(self, event: BrowserTable.Opened) -> None:
        if event.key == BrowserTable.UP:
            self._open(self._here.parent, highlight=str(self._here))
        else:
            self._open(Path(event.key))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        files = self._chosen()
        if not files:
            self._set_error("Tick the PDFs to import with Space.")
            return
        try:
            imported = documents.import_all([(Path(file.key), file.name) for file in files], self.folder)
        except documents.DocumentError as exc:
            self._set_error(str(exc))
            return
        self.app.notify(documents.import_message(imported), markup=False, timeout=10)
        self.dismiss(True)
