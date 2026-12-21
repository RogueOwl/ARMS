"""Branding screen: set a custom unit banner for the login screen."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Label, Static, TextArea

from arms import branding
from arms.button import Button


class BrandingScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(
                "Custom ASCII art/text banner shown on the login and account-creation "
                "screens. Leave blank (or Reset) to use the default ARMS logo instead.",
                classes="stats",
            )
            yield TextArea(
                branding.get_custom_banner_text(), id="banner_text", soft_wrap=False
            )
            yield Label("", id="status", classes="status")
            with Horizontal(classes="actions"):
                yield Button("&Save", id="save", variant="primary")
                yield Button("&Reset to Default", id="reset")
                yield Button("&Back", id="back")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        status = self.query_one("#status", Label)
        try:
            self._handle(event.button.id, status)
        except OSError as exc:
            status.update(f"Could not change the banner: {exc.strerror}")

    def _handle(self, button_id: str | None, status: Label) -> None:
        if button_id == "back":
            self.app.pop_screen()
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

    def action_go_back(self) -> None:
        self.app.pop_screen()
