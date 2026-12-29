"""Branding screen: set a custom unit banner for the login screen."""

from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Horizontal, ScrollableContainer, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Label, OptionList, Static, TextArea

from arms import branding
from arms.button import Button


class BigTextInput(TextArea):
    """Up and Down move between its lines, so Page Up and Page Down, which it
    has no use for, change the font."""

    BINDINGS = [
        ("pageup", "screen.previous_font", "Previous font"),
        ("pagedown", "screen.next_font", "Next font"),
    ]


class BigTextModal(ModalScreen[str]):
    """Turns text into big letters with figlet, redrawn with every change."""

    BINDINGS = [("escape", "cancel", "Cancel")]
    HELP = "Type your text above. Page Up and Page Down change the font."

    def __init__(self) -> None:
        super().__init__()
        self._fonts: list[Path] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="big_text"):
            with Horizontal(id="big_text_top"):
                with Vertical():
                    yield BigTextInput(id="figlet_text")
                    yield Static(self.HELP, id="figlet_status", markup=False)
                yield OptionList(id="figlet_fonts")
            with ScrollableContainer(id="figlet_scroll"):
                yield Static("", id="figlet_preview", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Use This", id="use", variant="primary")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#figlet_text").focus()
        self.run_worker(self._load_fonts())

    async def _load_fonts(self) -> None:
        try:
            found = await asyncio.to_thread(branding.figlet_fonts)
        except branding.FigletError as exc:
            self._status(str(exc))
            return
        names = list(found)
        self._fonts = list(found.values())
        fonts = self.query_one("#figlet_fonts", OptionList)
        fonts.add_options([escape(name) for name in names])
        default = branding.DEFAULT_FONT
        fonts.highlighted = names.index(default) if default in names else 0

    def _status(self, message: str) -> None:
        self.query_one("#figlet_status", Static).update(message)

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self._redraw()

    def on_resize(self) -> None:
        if self.is_mounted:
            self._redraw()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self._redraw()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "use":
            self._redraw(use=True)
        else:
            self.action_cancel()

    def _redraw(self, use: bool = False) -> None:
        # Exclusive: an earlier drawing that's still running is out of date.
        self.run_worker(partial(self._draw_text, use), group="figlet", exclusive=True)

    async def _draw_text(self, use: bool) -> None:
        index = self.query_one("#figlet_fonts", OptionList).highlighted
        if index is None:
            return  # no fonts (yet)
        text = self.query_one("#figlet_text", TextArea).text.strip()
        preview = self.query_one("#figlet_preview", Static)
        if not text:
            preview.update("")
            self._status("Type some text first." if use else self.HELP)
            return
        width, _ = branding.max_size(*self.app.size)
        try:
            art = await asyncio.to_thread(branding.draw_text, text, self._fonts[index], width)
        except branding.FigletError as exc:
            preview.update("")
            self._status(str(exc))
            return
        if use and art:
            self.dismiss(art)
            return
        preview.update(art)
        if art:
            self._status(branding.describe_size(art, *self.app.size))
        else:
            self._status("This font doesn't have these characters.")

    def action_previous_font(self) -> None:
        self.query_one("#figlet_fonts", OptionList).action_cursor_up()

    def action_next_font(self) -> None:
        self.query_one("#figlet_fonts", OptionList).action_cursor_down()

    def action_cancel(self) -> None:
        self.dismiss(None)


class BrandingScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Custom ASCII art/text banner shown on the login and account-creation "
                "screens. Leave blank (or Reset) to use the default ARMS logo instead. "
                "Big Text makes one from your own words.",
                classes="stats",
            )
            yield TextArea(
                branding.get_custom_banner_text(), id="banner_text", soft_wrap=False
            )
            yield Static("", id="banner_size", markup=False)
            yield Label("", id="status", classes="status")
            with Horizontal(classes="actions compact"):
                yield Button("&Save", id="save", variant="primary")
                yield Button("Big &Text...", id="big_text_button")
                yield Button("&Reset to Default", id="reset")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self._show_size()

    def on_resize(self) -> None:
        if self.is_mounted:
            self._show_size()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self._show_size()

    def _show_size(self) -> None:
        text = self.query_one("#banner_text", TextArea).text
        size = branding.describe_size(text, *self.app.size)
        self.query_one("#banner_size", Static).update(size)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        status = self.query_one("#status", Label)
        try:
            self._handle(event.button.id, status)
        except OSError as exc:
            status.update(f"Could not change the banner: {exc.strerror}")

    def _handle(self, button_id: str | None, status: Label) -> None:
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "big_text_button":
            self.app.push_screen(BigTextModal(), self._on_big_text)
        elif button_id == "save":
            text = self.query_one("#banner_text", TextArea).text
            if text.strip():
                branding.set_custom_banner(text)
                status.update("Saved - this banner will show on the login screen.")
            else:
                branding.clear_custom_banner()
                status.update("Blank banner - the default ARMS logo will show instead.")
        elif button_id == "reset":
            branding.clear_custom_banner()
            self.query_one("#banner_text", TextArea).text = ""
            status.update("Reset - the default ARMS logo will show on the login screen.")

    def _on_big_text(self, art: str | None) -> None:
        if not art:
            return
        editor = self.query_one("#banner_text", TextArea)
        # An edit, unlike setting .text, can be undone with Ctrl+Z.
        editor.replace(art, (0, 0), editor.document.end)
        editor.move_cursor((0, 0))
        # Scrolls it into view, with the message, on a small terminal.
        self.query_one("#save", Button).focus()
        self.query_one("#status", Label).update("Not saved yet - change it if you like, then press Save.")

    def action_go_back(self) -> None:
        self.app.pop_screen()
