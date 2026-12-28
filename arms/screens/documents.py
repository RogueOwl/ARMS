"""Documents screen: other PDFs to print, such as SOPs and blank forms.

They're imported from a file, or on dedicated systems from a USB drive or
phone, and kept in arms.documents' folder for anyone to print, rename or
delete later.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from rich.markup import escape

from textual.app import ComposeResult
from textual.coordinate import Coordinate
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Static, Switch

from arms import documents, system
from arms.button import Button
from arms.screens.armorers import ConfirmModal
from arms.screens.print_modal import PrintModal
from arms.sortable import FilterInput, SortableDataTable
from arms.toggle import TextSwitch


class PrintDocumentModal(PrintModal):
    double_sided_setting = "document_double_sided"

    def __init__(self, path: Path, data: bytes) -> None:
        super().__init__()
        self.data = data
        # For a form only Adobe Reader opens, Print sends the blank copy ARMS
        # draws, but saving keeps the original, which Adobe Reader can fill in.
        self.drawing = documents.drawing(data, path.stem)
        # None if it can't be told, as in some encrypted PDFs: then the
        # switch is offered anyway, in case it has more than one.
        self.pages = self.drawing.pages
        pages = f" ({self.pages} pages)" if self.pages and self.pages > 1 else ""
        self.heading = f"Print {escape(path.name)}{pages}"  # shown as markup
        self.can_print = self.drawing.data is not None
        if self.drawing.adobe_only and self.can_print:
            self.heading += (
                ": a blank copy that ARMS draws itself, as the file only opens in Adobe Reader. "
                "Saving keeps the original."
            )
        elif not self.can_print:
            self.heading = (
                f"{escape(path.name)} only opens in Adobe Reader: printed here, it would only be a "
                f"page saying so. {escape(self.drawing.problem)} Save it to open in Adobe Reader "
                "on another computer, or print it to a PDF there and import that. (ARMS draws DA "
                "2062s and DA 3749s itself, on their own screens.)"
            )
        self.job_title = path.name
        self.short_name = path.stem

    def build_pdf(self) -> bytes:
        return self.data

    def print_pdf(self) -> bytes:
        return self.drawing.data or self.data

    def compose_options(self) -> ComposeResult:
        if not self.can_print:
            return
        # One row for both, or the buttons don't fit on an 80x24 terminal.
        with Horizontal(classes="field-row"):
            if self.pages != 1:
                # CUPS leaves the others out, so a saved PDF still has them all.
                yield Label("Print first page only:")
                yield TextSwitch(False, id="first_page")
            yield Label("Copies:")
            yield Input("1", id="copies", restrict="[0-9]*", max_length=2)

    def copies(self) -> int:
        copies = int(self.query_one("#copies", Input).value or 0)
        if copies < 1:
            raise ValueError("Enter how many copies to print, from 1 to 99.")
        return copies

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "copies":
            self.query_one("#print", Button).press()

    def page_ranges(self) -> str:
        if self.can_print and self.pages != 1 and self.query_one("#first_page", Switch).value:
            return "1"
        return ""


class ImportFileModal(ModalScreen[bool]):
    """A file on this computer, typed or found with Browse..., or on dedicated
    systems, from a USB drive or phone instead of Browse... (where ARMS mounts
    drives itself, and its account has no files worth browsing). Both open a
    dialog of their own, like To USB... in the print dialog."""

    def __init__(self, folder: Path) -> None:
        super().__init__()
        self.folder = folder

    def compose(self) -> ComposeResult:
        dedicated = system.is_dedicated()  # elsewhere, ARMS may not open drives
        with VerticalScroll(classes="form-box"):
            yield Static(
                "Import PDFs from a USB drive or phone, or a PDF from a file on this computer."
                if dedicated
                else "Import PDFs from this computer, such as a mounted USB drive: browse for them, "
                "or type a PDF's file name.",
                classes="stats",
            )
            yield Input(placeholder="PDF file, such as /media/usb/SOP.pdf", id="import_path")
            # markup=False: shows file paths.
            yield Label("", id="import_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                if dedicated:
                    yield Button("From &USB...", variant="primary", id="usb_import")
                else:
                    yield Button("&Browse...", variant="primary", id="browse")
                yield Button("&Import File", id="import_file")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#usb_import" if system.is_dedicated() else "#browse").focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "usb_import":
            from arms.screens.system import UsbImportModal

            self.app.push_screen(UsbImportModal(self.folder), self._on_usb_result)
        elif event.button.id == "browse":
            from arms.screens.file_browser import BrowseModal

            # From what's typed, if it's a folder, such as one pasted in.
            text = self.query_one("#import_path", Input).value.strip()
            try:
                start = Path(text).expanduser().absolute() if text else None
            except RuntimeError:  # ~ with no home
                start = None
            if start is not None and not start.is_dir():
                start = start.parent if start.parent.is_dir() else None
            self.app.push_screen(BrowseModal(self.folder, start), self._on_usb_result)
        else:
            self._import()

    def _on_usb_result(self, imported: bool | None) -> None:
        if imported:
            self.dismiss(True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._import()

    def _import(self) -> None:
        error = self.query_one("#import_error", Label)
        text = self.query_one("#import_path", Input).value.strip()
        if not text:
            error.update("Enter the PDF's file name.")
            return
        try:
            path = documents.import_file(Path(text).expanduser().absolute(), self.folder)
        except (documents.DocumentError, RuntimeError) as exc:  # RuntimeError: ~ with no home
            error.update(str(exc))
            return
        self.app.notify(documents.import_message([path]), markup=False, timeout=10)
        self.dismiss(True)


class RenameDocumentModal(ModalScreen["Path | None"]):
    """Dismisses with where the document is now, or None if it wasn't renamed."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box"):
            yield Static(f"Rename {escape(self.path.name)} to:", classes="stats")
            yield Input(self.path.stem, placeholder="New name", id="new_name")
            # markup=False: shows file names.
            yield Label("", id="rename_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Rename", variant="primary", id="rename")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#new_name", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
        else:
            self._rename()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._rename()

    def _rename(self) -> None:
        try:
            path = documents.rename(self.path, self.query_one("#new_name", Input).value)
        except documents.DocumentError as exc:
            self.query_one("#rename_error", Label).update(str(exc))
            return
        if path != self.path:
            self.app.notify(f"Renamed to {path.name}.", markup=False)
        self.dismiss(path)


class DocumentsScreen(Screen):
    # PublicationsScreen changes these.
    folder_name = "documents"
    what = "document"
    print_modal = PrintDocumentModal

    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Other PDFs to print, such as SOPs and blank forms. Everyone using ARMS on this "
                "computer sees them. They aren't part of the backups.",
                classes="stats",
            )
            yield FilterInput("documents_table", "Filter by name...")
            yield SortableDataTable(id="documents_table", cursor_type="row")
            # markup=False: shows file names.
            yield Label("", id="documents_error", classes="error", markup=False)
            with Horizontal(classes="actions compact"):
                yield Button("&Print...", id="print_document", variant="primary")
                # From USB... is in the Import dialog: one more button here
                # wouldn't fit across 80 columns.
                yield Button("&Rename...", id="rename_document")
                yield Button("&Import...", id="import_document")
                yield Button("&Delete", id="delete_document", variant="error")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#documents_table", DataTable).add_columns("Name", "Pages", "Size", "Added")
        self._reload()
        table = self.query_one("#documents_table", DataTable)
        (table if table.row_count else self.query_one("#import_document")).focus()

    def on_screen_resume(self) -> None:
        self._reload()  # someone else may have changed them meanwhile

    def _folder(self) -> Path:
        return documents.documents_dir(self.app.db_path, self.folder_name)

    def _reload(self, follow: str | None = None) -> None:
        """Keeps the cursor on the same document (or on `follow`), as reloading
        may move it to another row."""
        table = self.query_one("#documents_table", SortableDataTable)
        if follow is None and table.row_count:
            follow = table.coordinate_to_cell_key(Coordinate(table.cursor_row, 0)).row_key.value
        rows = []
        for path in documents.list_documents(self._folder()):
            try:
                info = path.stat()
            except OSError:
                continue  # deleted since it was listed
            details = documents.info(path)
            if details is None:
                pages = ""
            elif not details.printable:
                pages = "Adobe only"  # see PrintDocumentModal
            else:
                pages = str(details.pages or "?")
            cells = (
                escape(path.name),
                pages,
                f"{max(info.st_size / 1024, 1):,.0f} KB",
                f"{datetime.fromtimestamp(info.st_mtime):%Y-%m-%d}",
            )
            rows.append((cells, path.name, path.name))
        table.load_rows(rows)
        keys = [table.coordinate_to_cell_key(Coordinate(row, 0)).row_key.value for row in range(table.row_count)]
        if follow in keys:
            table.move_cursor(row=keys.index(follow))

    def _selected(self) -> Path | None:
        table = self.query_one("#documents_table", SortableDataTable)
        if not table.row_count:
            self.query_one("#documents_error", Label).update(f"There's no {self.what} here. Import one first.")
            return None
        key = table.coordinate_to_cell_key(Coordinate(table.cursor_row, 0)).row_key.value
        return self._folder() / key

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        error = self.query_one("#documents_error", Label)
        error.update("")
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "import_document":
            try:
                folder = documents.make_documents_dir(self.app.db_path, self.folder_name)
            except OSError as exc:
                error.update(f"Could not make the {self.what}s folder: {exc.strerror or exc}")
                return
            self.app.push_screen(ImportFileModal(folder))
        elif button_id == "rename_document" and (path := self._selected()):
            self.app.push_screen(RenameDocumentModal(path), self._on_renamed)
        elif button_id == "print_document" and (path := self._selected()):
            try:
                data = documents.read(path)
            except documents.DocumentError as exc:
                error.update(str(exc))
                self._reload()
                return
            self.app.push_screen(self.print_modal(path, data))
        elif button_id == "delete_document" and (path := self._selected()):
            self.app.push_screen(
                ConfirmModal(f"Delete {escape(path.name)}? It can't be printed from ARMS again.", "&Delete"),
                lambda confirmed: self._delete(path) if confirmed else None,
            )

    def _on_renamed(self, path: Path | None) -> None:
        if path is not None:
            self._reload(follow=path.name)  # stay on it, wherever its new name sorts

    def _delete(self, path: Path) -> None:
        try:
            documents.delete(path)
        except documents.DocumentError as exc:
            self.query_one("#documents_error", Label).update(str(exc))
            return
        self.app.notify(f"Deleted {path.name}.", markup=False)
        self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
