"""PrintModal: the dialog for printing a generated PDF, or saving it to print later."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Select, Static, Switch

from arms import db, printing, system
from arms.button import Button
from arms.toggle import TextSwitch


def _default_pdf_path(short_name: str) -> Path:
    """A dated file name that isn't taken yet, in ~/Documents if there is one."""
    folder = Path.home() / "Documents"
    if not folder.is_dir():
        folder = Path.home()
    return system.free_path(folder, _default_stem(short_name))


def _default_stem(short_name: str) -> str:
    return f"{short_name.replace(' ', '-')}-{db.now_str()}"


class PrintModal(ModalScreen[bool]):
    """Subclasses set these and define build_pdf()."""

    heading = ""
    job_title = ""  # what the print queue shows
    short_name = ""  # for messages and the suggested file name
    sides = ""  # CUPS sides= value, blank for the printer's default
    # A settings name, to offer a Double-sided switch remembered there
    # ("on", or anything else for off). It then decides sides instead.
    double_sided_setting = ""
    can_print = True  # False keeps Print off, leaving only saving

    def build_pdf(self) -> bytes:
        """May raise ValueError, with a message to show."""
        raise NotImplementedError

    def print_pdf(self) -> bytes:
        """What Print sends, if not what's saved."""
        return self.build_pdf()

    def compose_options(self) -> ComposeResult:
        """More fields, below Double-sided."""
        yield from ()

    def page_ranges(self) -> str:
        """Which pages to print, such as 1; blank for all of them. Raises
        ValueError, like copies()."""
        return ""

    def copies(self) -> int:
        """How many to print: 1, unless compose_options() includes
        compose_copies(). Raises ValueError, with a message to show, if what's
        typed won't do."""
        for field in self.query("#copies").results(Input):
            copies = int(field.value or 0)
            if copies < 1:
                raise ValueError("Enter how many copies to print, from 1 to 99.")
            return copies
        return 1

    def compose_copies(self) -> ComposeResult:
        yield Label("Copies:")
        yield Input("1", id="copies", restrict="[0-9]*", max_length=2)

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight"):
            yield Static(self.heading, classes="stats")
            yield Select([], id="printer", prompt="Looking for printers...", disabled=True)
            if self.double_sided_setting:
                with Horizontal(classes="field-row"):
                    yield Label("Double-sided (needs a duplex printer):")
                    yield TextSwitch(
                        db.get_setting(self.app.conn, self.double_sided_setting) == "on",
                        id="double_sided",
                    )
            yield from self.compose_options()
            self._suggested_path = str(_default_pdf_path(self.short_name))
            yield Input(value=self._suggested_path, placeholder="PDF file", id="pdf_path")
            # markup=False: shows file paths and messages from the print system.
            yield Label("", id="print_error", classes="error", markup=False)
            with Horizontal(classes="actions compact"):
                yield Button("&Print", variant="primary", id="print", disabled=True)
                yield Button("&Save PDF", id="save_pdf")
                if system.is_dedicated():  # elsewhere, ARMS may not open drives
                    yield Button("To &USB...", id="usb_pdf")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#pdf_path", Input).focus()
        self.run_worker(self._load_printers())

    async def _load_printers(self) -> None:
        printers, default = await asyncio.to_thread(printing.list_printers)
        select = self.query_one("#printer", Select)
        if not printers:
            select.prompt = "No printers - add one on the Printers screen"
            return
        select.prompt = "Select printer"
        select.set_options([(name, name) for name in printers])
        if default or len(printers) == 1:
            select.value = default or printers[0]
        select.disabled = False
        self.query_one("#print", Button).disabled = not self.can_print

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "save_pdf":
            self._save_pdf()
        elif event.button.id == "usb_pdf":
            self._save_to_usb()
        elif event.button.id == "print" and self.can_print:
            select = self.query_one("#printer", Select)
            if select.is_blank():
                self.query_one("#print_error", Label).update("Select a printer.")
                return
            try:
                copies = self.copies()
                page_ranges = self.page_ranges()
            except ValueError as exc:
                self.query_one("#print_error", Label).update(str(exc))
                return
            # Until lp answers, a second press would queue a second copy.
            self._set_busy(True)
            self.run_worker(self._print(select.value, copies, page_ranges))

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if event.switch.id == "double_sided":
            db.set_setting(self.app.conn, self.double_sided_setting, "on" if event.value else "off")

    def _sides(self) -> str:
        if not self.double_sided_setting:
            return self.sides
        # Long edge: the back reads the same way up as the front, on portrait pages.
        return "two-sided-long-edge" if self.query_one("#double_sided", Switch).value else "one-sided"

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "pdf_path" and not self.query_one("#save_pdf", Button).disabled:
            self._save_pdf()
        elif event.input.id == "copies":
            self.query_one("#print", Button).press()

    def _set_busy(self, busy: bool) -> None:
        for button in self.query(Button):
            button.disabled = busy

    async def _print(self, printer: str, copies: int, page_ranges: str) -> None:
        sides = self._sides()
        try:
            data = self.print_pdf()
            await asyncio.to_thread(
                printing.print_pdf, data, printer, self.job_title, sides, page_ranges, copies
            )
        except (printing.PrintError, ValueError) as exc:
            self.query_one("#print_error", Label).update(str(exc))
            self._set_busy(False)
            return
        what = f"{copies} copies of {self.short_name}" if copies > 1 else self.short_name
        self.app.notify(f"{what} sent to {printer}.", markup=False)
        self.dismiss(True)

    def _save_to_usb(self) -> None:
        from arms.screens.system import UsbPdfModal

        # Only the name typed there matters, as the folder is on this computer.
        # Unless it's the suggested one, which avoids files in that folder.
        field = self.query_one("#pdf_path", Input)
        stem = re.sub(r"\.pdf$", "", Path(field.value.strip()).name, flags=re.IGNORECASE)
        if not stem or field.value == self._suggested_path:
            stem = _default_stem(self.short_name)
        # Built here, because the database can't be used from another thread.
        try:
            data = self.build_pdf()
        except ValueError as exc:
            self.query_one("#print_error", Label).update(str(exc))
            return
        self.app.push_screen(UsbPdfModal(data, stem), self._on_usb_result)

    def _on_usb_result(self, saved: bool | None) -> None:
        if saved:
            self.dismiss(True)

    def _save_pdf(self) -> None:
        error = self.query_one("#print_error", Label)
        text = self.query_one("#pdf_path", Input).value.strip()
        if not text:
            error.update("Enter a file name for the PDF.")
            return
        try:
            path = Path(text).expanduser().absolute()
            if path.suffix.lower() != ".pdf":
                path = path.with_name(path.name + ".pdf")
            data = self.build_pdf()
            with path.open("xb") as file:  # "x": never overwrite an existing file
                file.write(data)
        except FileExistsError:
            error.update("That file already exists - choose another name.")
            return
        except (OSError, RuntimeError, ValueError) as exc:
            error.update(f"Could not save: {getattr(exc, 'strerror', None) or exc}")
            return
        self.app.notify(f"{self.short_name} saved to {path}", markup=False)
        self.dismiss(True)
