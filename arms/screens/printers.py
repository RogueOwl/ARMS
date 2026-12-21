"""Printers screen: add, remove and test the CUPS printers ARMS prints to.

ARMS keeps no printer settings of its own - this is a front end to CUPS, so
a printer set up here works in other programs too, and the other way round.
CUPS decides who may change printers, by Linux account.
"""

from __future__ import annotations

import asyncio

from rich.markup import escape
from rich.text import Text

from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, OptionList, Select, Static

from arms import db, printing
from arms.button import Button
from arms.pdf import PAGE_HEIGHT, PDF
from arms.screens.armorers import ConfirmModal
from arms.sortable import SortableDataTable

_MAX_SUGGESTIONS = 50


def _test_page(printer: str) -> bytes:
    pdf = PDF("ARMS test page")
    pdf.add_page()
    pdf.text(54, PAGE_HEIGHT - 72, "ARMS test page", 18, bold=True)
    pdf.text(54, PAGE_HEIGHT - 96, f"Printer: {printer}", 11)
    pdf.text(54, PAGE_HEIGHT - 112, f"Date: {db.now_str()}", 11)
    return pdf.to_bytes()


class AddPrinterModal(ModalScreen[bool]):
    def __init__(self) -> None:
        super().__init__()
        self._drivers: list[printing.Driver] = []
        self._matches: list[printing.Driver] = []
        self._picked: printing.Driver | None = None

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight"):
            yield Static("Add Printer", classes="stats")
            yield Select([], id="device", prompt="Looking for printers...", disabled=True)
            yield Input(placeholder="Address (e.g. 192.168.1.50)", id="address")
            yield Input(placeholder="Name (e.g. Arms_Room)", id="name")
            yield Input(placeholder="Driver: blank = automatic, or type a model", id="driver")
            yield OptionList(id="driver_suggestions")
            # markup=False: shows messages from the print system.
            yield Label("", id="print_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Add", variant="primary", id="add")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#driver_suggestions").display = False
        self.query_one("#address", Input).focus()
        self.run_worker(self._load_devices())
        self.run_worker(self._load_drivers())

    async def _load_devices(self) -> None:
        select = self.query_one("#device", Select)
        try:
            devices = await asyncio.to_thread(printing.find_devices)
        except printing.PrintError as exc:
            select.prompt = "Could not look for printers"
            self._set_error(str(exc))
            return
        if not devices:
            select.prompt = "None found - enter the address below"
            return
        select.prompt = "Found printers - select one"
        select.set_options([(Text(device.label), device.uri) for device in devices])
        select.disabled = False

    async def _load_drivers(self) -> None:
        try:
            self._drivers = await asyncio.to_thread(printing.list_drivers)
        except printing.PrintError:
            return  # driverless printers can still be added
        self._update_suggestions()

    def _set_error(self, message: str) -> None:
        self.query_one("#print_error", Label).update(message)

    def on_select_changed(self, event: Select.Changed) -> None:
        if not event.select.is_blank():
            self.query_one("#address", Input).value = str(event.value)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "driver":
            self._update_suggestions()

    def _chosen_driver(self) -> printing.Driver | None:
        text = self.query_one("#driver", Input).value.strip().casefold()
        if self._picked is not None and self._picked.name.casefold() == text:
            return self._picked  # several drivers can share a name
        return next((d for d in self._drivers if d.name.casefold() == text), None)

    def _update_suggestions(self) -> None:
        words = self.query_one("#driver", Input).value.casefold().split()
        self._matches = []
        if words and self._chosen_driver() is None:
            self._matches = [
                d for d in self._drivers if all(word in d.name.casefold() for word in words)
            ][:_MAX_SUGGESTIONS]
        suggestions = self.query_one("#driver_suggestions", OptionList)
        suggestions.clear_options()
        suggestions.add_options([Text(d.name) for d in self._matches])
        suggestions.display = bool(self._matches)
        if self._matches:
            self.call_after_refresh(suggestions.scroll_visible, animate=False)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        driver = self.query_one("#driver", Input)
        self._picked = self._matches[event.option_index]
        driver.value = self._picked.name
        driver.focus()

    def on_key(self, event: events.Key) -> None:
        # Down from the driver box enters its suggestions; Up from the first goes back.
        suggestions = self.query_one("#driver_suggestions", OptionList)
        driver = self.query_one("#driver", Input)
        if not suggestions.display:
            return
        if event.key == "down" and self.focused is driver:
            suggestions.focus()
            suggestions.highlighted = 0
        elif event.key == "up" and self.focused is suggestions and suggestions.highlighted in (0, None):
            driver.focus()
        else:
            return
        event.stop()
        event.prevent_default()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "add":
            self._add()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not self.query_one("#add", Button).disabled:
            self._add()

    def _add(self) -> None:
        name = self.query_one("#name", Input).value.strip()
        driver = self._chosen_driver()
        try:
            uri = printing.normalize_uri(self.query_one("#address", Input).value)
        except printing.PrintError as exc:
            self._set_error(str(exc))
            return
        if not name:
            self._set_error("Enter a name for the printer.")
            return
        if driver is None and self.query_one("#driver", Input).value.strip():
            self._set_error("Pick a driver from the list, or leave it blank.")
            return
        self._set_error("Adding the printer...")
        self._set_busy(True)
        self.run_worker(self._add_printer(name, uri, driver.model if driver else None))

    def _set_busy(self, busy: bool) -> None:
        for button in self.query(Button):
            button.disabled = busy

    async def _add_printer(self, name: str, uri: str, model: str | None) -> None:
        try:
            await asyncio.to_thread(printing.add_printer, name, uri, model)
        except printing.PrintError as exc:
            self._set_error(str(exc))
            self._set_busy(False)
            return
        self.app.notify(f"Added {name}. Print a test page to check it.", markup=False)
        self.dismiss(True)


class PrintersScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self) -> None:
        super().__init__()
        self._printers: dict[str, printing.Printer] = {}

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Printers set up on this computer. The default is preselected when printing.",
                classes="stats",
            )
            yield SortableDataTable(id="printers_table", cursor_type="row")
            yield Label("", id="print_error", classes="error", markup=False)
            # Two rows: six buttons in one run off an 80-column terminal.
            with Horizontal(classes="actions"):
                yield Button("&Add...", id="add", variant="primary")
                yield Button("&Set Default", id="set_default")
                yield Button("&Test Page", id="test_page")
            with Horizontal(classes="actions"):
                yield Button("&Resume", id="resume")
                yield Button("Re&move", id="remove", variant="error")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#printers_table", DataTable)
        table.add_columns("Name", "Default", "Status", "Connection")
        table.focus()
        self._reload()

    def _reload(self) -> None:
        self.run_worker(self._load(), group="load", exclusive=True)

    def _set_error(self, message: str) -> None:
        self.query_one("#print_error", Label).update(message)

    async def _load(self) -> None:
        try:
            printers = await asyncio.to_thread(printing.printer_details)
        except printing.PrintError as exc:
            printers = []
            self._set_error(str(exc))
        table = self.query_one("#printers_table", SortableDataTable)
        previous = self._selected()
        self._printers = {p.name: p for p in printers}
        # escape(): an IPv6 address has [brackets], which cells treat as markup.
        table.load_rows(
            (
                (
                    escape(p.name),
                    "Yes" if p.is_default else "",
                    "Paused" if p.paused else "Ready",
                    escape(p.uri) or "(found on network)",
                ),
                p.name,
                p.name,
            )
            for p in printers
        )
        if previous is not None and previous.name in self._printers:
            table.move_cursor(row=table.get_row_index(previous.name))

    def _selected(self) -> printing.Printer | None:
        table = self.query_one("#printers_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return self._printers.get(row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "back":
            self.app.pop_screen()
            return
        self._set_error("")
        if button_id == "add":
            self.app.push_screen(AddPrinterModal(), lambda added: added and self._reload())
            return
        printer = self._selected()
        if printer is None:
            self._set_error("No printer selected - use Add to set one up.")
            return
        name = printer.name
        if button_id == "set_default":
            self._start(f"{name} is now the default.", printing.set_default_printer, name)
        elif button_id == "test_page":
            self._start(
                f"Test page sent to {name}.",
                printing.print_pdf, _test_page(name), name, "ARMS test page",
            )  # fmt: skip
        elif button_id == "resume":
            if not printer.paused:
                self._set_error(f"{name} isn't paused.")
                return
            self._start(f"{name} resumed.", printing.resume_printer, name)
        elif button_id == "remove":
            if not printer.uri:
                self._set_error("CUPS found this printer on the network, so it can't be removed.")
                return
            self.app.push_screen(
                ConfirmModal(
                    f"Remove printer '{escape(name)}' from this computer? Other programs "
                    "will no longer be able to use it, and its waiting jobs are cancelled.",
                    "Re&move",
                ),
                lambda ok: ok and self._start(f"{name} removed.", printing.remove_printer, name),
            )

    def _start(self, done: str, function, *args) -> None:
        self._set_busy(True)  # until CUPS answers, a second press would repeat it
        self.run_worker(self._run_action(done, function, *args))

    def _set_busy(self, busy: bool) -> None:
        for button in self.query(".actions Button"):
            button.disabled = busy

    async def _run_action(self, done: str, function, *args) -> None:
        try:
            await asyncio.to_thread(function, *args)
        except printing.PrintError as exc:
            self._set_error(str(exc))
        else:
            self.app.notify(done, markup=False)
            self._reload()
        self._set_busy(False)
        self.query_one("#printers_table").focus()  # disabling the pressed button dropped focus

    def action_go_back(self) -> None:
        self.app.pop_screen()
