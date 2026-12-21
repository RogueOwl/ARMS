"""Armorer login screen."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Input, Label, Static

from arms import auth, branding, db
from arms.button import Button


class LoginScreen(Screen):
    def __init__(self, notice: str = "") -> None:
        super().__init__()
        self.notice = notice

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="screen-content"):
            yield Static(branding.get_banner(), classes="banner", markup=False)
            with Vertical(classes="form-box"):
                yield Static(self.notice or "ARMS login", classes="stats")
                yield Input(placeholder="Username", id="username")
                yield Input(placeholder="Password", password=True, id="password")
                yield Label("", id="error", classes="error")
                yield Button("&Log In", variant="primary", id="login")

    def on_mount(self) -> None:
        self.query_one("#username", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._attempt_login()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "login":
            self._attempt_login()

    def _attempt_login(self) -> None:
        username = self.query_one("#username", Input).value.strip()
        password = self.query_one("#password", Input).value
        error = self.query_one("#error", Label)

        user_row = db.get_user_by_username(self.app.conn, username)
        if user_row is None or not auth.verify_password(
            password, user_row["password_salt"], user_row["password_hash"]
        ):
            error.update("Invalid username or password.")
            return
        if not user_row["active"]:
            error.update("This account has been deactivated.")
            return

        self.app.login(user_row)
