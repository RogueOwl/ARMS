"""First-run screen: create the initial armorer account."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Input, Label, Static

from arms import auth, branding, db
from arms.button import Button


class BootstrapScreen(Screen):
    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="screen-content"):
            yield Static(branding.get_banner(), classes="banner", markup=False)
            with Vertical(classes="form-box"):
                yield Static("Welcome to ARMS - create the first armorer account", classes="stats")
                yield Input(placeholder="Username", id="username")
                yield Input(placeholder="Password", password=True, id="password")
                yield Input(placeholder="Confirm password", password=True, id="confirm")
                yield Label("", id="error", classes="error")
                yield Button("&Create Account", variant="primary", id="create")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "create":
            return
        username = self.query_one("#username", Input).value.strip()
        password = self.query_one("#password", Input).value
        confirm = self.query_one("#confirm", Input).value
        error = self.query_one("#error", Label)

        if not username or not password:
            error.update("Username and password are required.")
            return
        if password != confirm:
            error.update("Passwords do not match.")
            return

        salt, password_hash = auth.hash_password(password)
        # The first account is always an admin - otherwise nobody could
        # create or manage the rest.
        db.create_user(self.app.conn, username, password_hash, salt, is_admin=True)
        user_row = db.get_user_by_username(self.app.conn, username)
        self.app.login(user_row)
