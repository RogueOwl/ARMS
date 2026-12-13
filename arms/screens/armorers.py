"""Armorer account management screen."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static

from arms import auth, db, sortable


class AddArmorerModal(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Armorer Account", classes="stats")
            yield Input(placeholder="Username", id="username")
            yield Input(placeholder="Password", password=True, id="password")
            yield Input(placeholder="Confirm password", password=True, id="confirm")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("Add", variant="primary", id="add")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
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
        if db.get_user_by_username(self.app.conn, username) is not None:
            error.update(f"Username '{username}' already exists.")
            return

        salt, password_hash = auth.hash_password(password)
        db.create_user(self.app.conn, username, password_hash, salt)
        self.dismiss(True)


class ArmorersScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield DataTable(id="users_table", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Add Armorer", id="add", variant="primary")
                yield Button("Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#users_table", DataTable).add_columns("ID", "Username", "Created At")
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _reload(self) -> None:
        table = self.query_one("#users_table", DataTable)
        table.clear()
        for u in db.list_users(self.app.conn):
            table.add_row(str(u["id"]), u["username"], u["created_at"], key=str(u["id"]))
        sortable.reset_sort_state(table)

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        sortable.handle_header_selected(event)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        elif event.button.id == "add":
            self.app.push_screen(AddArmorerModal(), self._on_modal_result)

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
