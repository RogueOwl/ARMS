"""Publications screen: regulations to read, search and print.

They're imported, renamed and deleted like the Documents screen's PDFs, but
kept in a folder of their own. See arms.publications for how they're read.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from rich.markup import escape
from rich.text import Text

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.coordinate import Coordinate
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Static

from arms import documents, publications
from arms.button import Button
from arms.screens.documents import DocumentsScreen, PrintDocumentModal
from arms.sortable import FilterInput, SortableDataTable


class PrintPublicationModal(PrintDocumentModal):
    """Takes which pages to print, as a whole regulation is rarely wanted."""

    double_sided_setting = "publication_double_sided"

    def __init__(self, path: Path, data: bytes, page: int | None = None) -> None:
        super().__init__(path, data)
        self.page = page  # the one being read

    def compose_options(self) -> ComposeResult:
        if not self.can_print:
            return
        with Horizontal(classes="field-row"):
            yield Label("Pages:")
            yield Input(str(self.page or ""), placeholder="All, or 3,7-9", id="pages", restrict="[0-9, -]*")
            yield Label("Copies:")
            yield Input("1", id="copies", restrict="[0-9]*", max_length=2)

    def page_ranges(self) -> str:
        text = re.sub(r"\s", "", self.query_one("#pages", Input).value)
        if not text:
            return ""
        last = 0
        for part in text.split(","):
            match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
            if not match:
                raise ValueError("Enter pages such as 12, 3-5 or 3,7-9, or nothing for all of them.")
            first, end = int(match[1]), int(match[2] or match[1])
            # CUPS only takes them in ascending order.
            if first <= last or end < first:
                raise ValueError("Enter the pages in order, from 1 up.")
            last = end
        if self.pages and last > self.pages:
            raise ValueError(f"It only has {self.pages} pages.")
        return text

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "pages":
            self.query_one("#print", Button).press()


class PublicationsScreen(DocumentsScreen):
    folder_name = publications.FOLDER
    what = "publication"
    print_modal = PrintPublicationModal

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="publications_panel"):
            yield Static(
                "Regulations and other publications to read, search and print. Check that they're "
                "current: ARMS doesn't. They aren't part of the backups.",
                classes="stats",
            )
            with Horizontal(classes="item-row"):
                yield FilterInput("documents_table", "Filter by name...")
                yield Input(placeholder="Search their text, then Enter...", id="search_text")
            yield SortableDataTable(id="documents_table", cursor_type="row")
            # markup=False: shows file names.
            yield Label("", id="documents_error", classes="error", markup=False)
            with Horizontal(classes="actions compact"):
                yield Button("&Read", id="read_publication", variant="primary")
                yield Button("&Print...", id="print_document")
                yield Button("Re&name...", id="rename_document")
                yield Button("&Import...", id="import_document")
                yield Button("&Delete", id="delete_document", variant="error")
                yield Button("&Back", id="back")
        yield Footer()

    # Textual calls DocumentsScreen's handlers as well as these.
    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "read_publication":
            event.prevent_default()  # that one would clear an error shown here
            self.query_one("#documents_error", Label).update("")
            self._read()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self._read()  # Enter, or a click on the highlighted row

    def _read(self) -> None:
        if path := self._selected():
            self.app.push_screen(ReaderScreen(path))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search_text" and event.value.strip():
            self.app.push_screen(SearchScreen(self._folder(), event.value.strip()))


class SearchScreen(Screen):
    """Every page with some text on it, in all publications."""

    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self, folder: Path, query: str) -> None:
        super().__init__()
        self.folder = folder
        self.search_text = query
        self._results: dict[str, publications.Result] = {}

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="search_panel"):
            yield Input(self.search_text, placeholder="Search every publication, then Enter...", id="search_again")
            yield Label("", id="search_status", markup=False)
            yield SortableDataTable(id="search_results", cursor_type="row")
            with Horizontal(classes="actions compact"):
                yield Button("&Read", id="read_result", variant="primary")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#search_results", DataTable).add_columns("Publication", "Page", "Found", "Text")
        self._search()

    def _search(self) -> None:
        self.query_one("#search_status", Label).update("Searching...")
        self.run_worker(self._load(self.search_text), exclusive=True)

    async def _load(self, query: str) -> None:
        results = await asyncio.to_thread(publications.search, self.folder, query)
        rows = []
        self._results = {}
        for number, result in enumerate(results.found):
            self._results[str(number)] = result
            cells = (escape(result.path.stem), result.page, result.count, escape(result.excerpt))
            rows.append((cells, str(number), ""))
        table = self.query_one("#search_results", SortableDataTable)
        table.load_rows(rows)
        count = len(rows)
        message = f"Found on {count} page{'' if count == 1 else 's'}." if count else "Not found."
        if results.cut_off:
            message = f"Found on more than {count} pages; these are the first. Search for something longer."
        # Never let "not found" hide that something wasn't searched.
        if len(results.problems) == 1:
            message += f" Not searched: {results.problems[0]}"
        elif results.problems:
            message += f" {len(results.problems)} publications could NOT be searched. The first: {results.problems[0]}"
        self.query_one("#search_status", Label).update(message)
        if rows:
            table.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.value.strip():
            self.search_text = event.value.strip()
            self._search()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self._read()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        else:
            self._read()

    def _read(self) -> None:
        table = self.query_one("#search_results", SortableDataTable)
        if table.row_count:
            key = table.coordinate_to_cell_key(Coordinate(table.cursor_row, 0)).row_key.value
            result = self._results[key]
            self.app.push_screen(ReaderScreen(result.path, result.page, self.search_text))

    def action_go_back(self) -> None:
        self.app.pop_screen()


class PageText(VerticalScroll, can_focus=True):
    """The page being read. Scrolling past its end goes on to the next one."""

    BINDINGS = [
        Binding("pagedown,space", "forward", "Read on", key_display="PgDn"),
        Binding("pageup", "backward", "Backward", show=False),
        Binding("left", "turn(-1)", "Previous page", show=False),
        Binding("right", "turn(1)", "Turn page", key_display="Left/Right"),
        Binding("/", "find", "Find", key_display="/"),
    ]

    def action_turn(self, step: int) -> None:
        self.screen.turn(step)

    def action_forward(self) -> None:
        if self.scroll_offset.y >= self.max_scroll_y:
            self.screen.turn(1)
        else:
            self.scroll_page_down(animate=False)

    def action_backward(self) -> None:
        if self.scroll_offset.y <= 0:
            self.screen.turn(-1, to_end=True)
        else:
            self.scroll_page_up(animate=False)

    def action_find(self) -> None:
        self.screen.query_one("#find", Input).focus()


class ReaderScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self, path: Path, page: int = 1, query: str = "") -> None:
        super().__init__()
        self.path = path
        self.page = page
        self.start_query = query
        self.pages: list[str] = []
        self._match: tuple[int, int] | None = None  # (page, start) of the one gone to

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="reader"):
            # markup=False: shows file names.
            yield Label("Opening...", id="reader_status", markup=False)
            with PageText(id="page"):
                yield Static(id="page_text")
            with Horizontal(classes="compact", id="reader_controls"):
                yield Input(self.start_query, placeholder="Find, then Enter...", id="find")
                yield Input(placeholder="Page", id="go_to", restrict="[0-9]*", max_length=5)
                yield Button("Pre&vious", id="previous")
                yield Button("&Next", id="next")
                yield Button("&Print...", id="print_publication")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#page").focus()
        self.run_worker(self._load())

    async def _load(self) -> None:
        try:
            self.pages = await asyncio.to_thread(publications.pages, self.path)
        except publications.PublicationError as exc:
            self._status(str(exc))
            return
        self.page = min(self.page, len(self.pages))
        spans = publications.find(self.pages[self.page - 1], self.start_query)
        self._show(match=spans[0][0] if spans else None)

    def _status(self, message: str = "") -> None:
        text = f"{self.path.stem}: page {self.page} of {len(self.pages)}" if self.pages else ""
        self.query_one("#reader_status", Label).update("  ".join(filter(None, [text, message])))

    def _show(self, match: int | None = None, to_end: bool = False, message: str = "") -> None:
        """Show self.page from its top, its end, or where a match starts."""
        text = self.pages[self.page - 1]
        shown = Text(text or "(No text on this page. Print it to see any pictures.)")
        for start, end in publications.find(text, self.query_one("#find", Input).value):
            shown.stylize("bold reverse" if start == match else "reverse", start, end)
        self._match = None if match is None else (self.page, match)
        self.query_one("#page_text", Static).update(shown)
        self._status(message)
        self.call_after_refresh(self._scroll, text, match, to_end)

    def _scroll(self, text: str, match: int | None, to_end: bool) -> None:
        area = self.query_one("#page", PageText)
        line = 0
        if match is not None:
            width = max(self.query_one("#page_text").content_size.width, 1)
            # A few lines above it, to show what it's part of.
            line = max(len(Text(text[:match] + "x").wrap(self.app.console, width)) - 4, 0)
        area.scroll_to(y=area.max_scroll_y if to_end else line, animate=False)

    def turn(self, step: int, to_end: bool = False) -> None:
        if 1 <= self.page + step <= len(self.pages):
            self.page += step
            self._show(to_end=to_end)

    def _find_next(self) -> None:
        """Go to the next match, going on from the start after the last page."""
        query = self.query_one("#find", Input).value
        if not self.pages:
            return
        if not query.strip():
            self._show()
            return
        after = self._match[1] if self._match and self._match[0] == self.page else -1
        count = len(self.pages)
        for step in range(count + 1):
            page = (self.page - 1 + step) % count + 1
            for start, _ in publications.find(self.pages[page - 1], query):
                if step or start > after:
                    wrapped = page < self.page or step == count
                    self.page = page
                    self._show(match=start, message="(from the start again)" if wrapped else "")
                    return
        self._status("Not found.")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "find":
            self._find_next()
        elif self.pages and event.value:
            number = int(event.value)
            event.input.clear()
            if not 1 <= number <= len(self.pages):
                self._status(f"There's no page {number}.")
                return
            self.page = number
            self._show()
            self.query_one("#page").focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "previous":
            self.turn(-1)
        elif event.button.id == "next":
            self.turn(1)
        else:
            try:
                data = documents.read(self.path)
            except documents.DocumentError as exc:
                self._status(str(exc))
                return
            self.app.push_screen(PrintPublicationModal(self.path, data, self.page if self.pages else None))

    def action_go_back(self) -> None:
        self.app.pop_screen()
