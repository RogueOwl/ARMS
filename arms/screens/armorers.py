"""Armorer account management screen.

Every armorer can view the account list and change their own password.
Admins can additionally add accounts, reset another account's password,
grant/revoke admin, and deactivate/reactivate accounts. Accounts are never
deleted - signouts/service_records reference users.id for auditing.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Select, Static, Switch

from arms import auth, db
from arms.button import Button
from arms.sortable import SortableDataTable
from arms.toggle import TextSwitch


class AddArmorerModal(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static("Add Armorer Account", classes="stats")
            yield Input(placeholder="Username", id="username")
            yield Input(placeholder="Password", password=True, id="password")
            yield Input(placeholder="Confirm password", password=True, id="confirm")
            with Horizontal(classes="field-row"):
                yield Label("Administrator:")
                yield TextSwitch(id="is_admin")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Add", variant="primary", id="add")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        username = self.query_one("#username", Input).value.strip()
        password = self.query_one("#password", Input).value
        confirm = self.query_one("#confirm", Input).value
        is_admin = self.query_one("#is_admin", Switch).value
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
        db.create_user(self.app.conn, username, password_hash, salt, is_admin=is_admin)
        self.dismiss(True)


class SetPasswordModal(ModalScreen[bool]):
    """Change a password. With require_current=True (changing your own) the
    current password must be entered; an admin resetting someone else's
    password skips that, since the point is they've forgotten it."""

    def __init__(self, user_row, require_current: bool) -> None:
        super().__init__()
        self.user_row = user_row
        self.require_current = require_current

    def compose(self) -> ComposeResult:
        title = (
            "Change Your Password"
            if self.require_current
            else f"Reset Password for '{self.user_row['username']}'"
        )
        with Vertical(classes="form-box"):
            yield Static(title, classes="stats")
            if self.require_current:
                yield Input(placeholder="Current password", password=True, id="current")
            yield Input(placeholder="New password", password=True, id="password")
            yield Input(placeholder="Confirm new password", password=True, id="confirm")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Save", variant="primary", id="save")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        password = self.query_one("#password", Input).value
        confirm = self.query_one("#confirm", Input).value
        error = self.query_one("#error", Label)

        if self.require_current:
            current = self.query_one("#current", Input).value
            # Re-read rather than trusting the row we were handed, in case it's stale.
            row = db.get_user(self.app.conn, self.user_row["id"])
            if not auth.verify_password(current, row["password_salt"], row["password_hash"]):
                error.update("Current password is incorrect.")
                return
        if not password:
            error.update("New password is required.")
            return
        if password != confirm:
            error.update("Passwords do not match.")
            return

        salt, password_hash = auth.hash_password(password)
        db.set_user_password(self.app.conn, self.user_row["id"], password_hash, salt)
        self.dismiss(True)


class ConfirmModal(ModalScreen[bool]):
    def __init__(self, message: str, confirm_label: str) -> None:
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(classes="form-box"):
            yield Static(self.message, classes="stats")
            with Horizontal(classes="actions"):
                yield Button(self.confirm_label, variant="error", id="confirm")
                yield Button("&Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")


_IDLE_CHOICES = {5: "5 minutes", 10: "10 minutes", 15: "15 minutes", 30: "30 minutes", 60: "1 hour", 0: "Never"}


class ArmorersScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield SortableDataTable(id="users_table", cursor_type="row")
            yield Label("", id="error", classes="error")
            yield Label("", id="status", classes="status")
            with Horizontal(classes="actions"):
                yield Button("&Change My Password", id="change_password", variant="primary")
                yield Button("&Back", id="back")
            with Horizontal(classes="actions compact", id="admin_actions"):
                yield Button("&Add Armorer", id="add", variant="primary")
                yield Button("&Reset Password", id="reset_password")
                yield Button("&Toggle Admin", id="toggle_admin")
                yield Button("(&De)activate", id="toggle_active", variant="warning")
            with Horizontal(classes="field-row", id="idle_row"):
                yield Label("Log out when ARMS isn't used for:")
                yield Select(
                    [(label, minutes) for minutes, label in _IDLE_CHOICES.items()],
                    value=self._idle_minutes(), allow_blank=False, id="idle_minutes",
                )  # fmt: skip
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#users_table", DataTable).add_columns("Username", "Role", "Status", "Created At")
        # Non-admins never see admin controls at all (rather than a row of
        # disabled buttons), same "hide what doesn't apply" reasoning as
        # SignInScreen's maintenance field.
        self.query_one("#admin_actions").display = self._is_admin()
        self.query_one("#idle_row").display = self._is_admin()
        self._reload()

    def on_screen_resume(self) -> None:
        self._reload()

    def _idle_minutes(self) -> int:
        minutes = db.get_idle_minutes(self.app.conn)
        return minutes if minutes in _IDLE_CHOICES else db.IDLE_MINUTES

    def on_select_changed(self, event: Select.Changed) -> None:
        # Also sent when the screen opens, with the value it already has.
        if event.value == self._idle_minutes() or not self._is_admin():
            return
        db.set_idle_minutes(self.app.conn, event.value)
        self.app.idle_minutes = event.value
        self._set_message(
            status=f"ARMS will log out after {_IDLE_CHOICES[event.value]} without use."
            if event.value else "ARMS won't log out by itself."
        )  # fmt: skip

    def _is_admin(self) -> bool:
        user = self.app.current_user
        return bool(user and user.get("is_admin"))

    def _reload(self) -> None:
        table = self.query_one("#users_table", DataTable)
        # Keep the cursor on the same row across reloads, so toggling an
        # account and then acting on it again doesn't silently jump to row 0.
        # Tracked by key, not position, since a sort may have reordered rows.
        previous = self._selected_user()
        table.clear()
        for u in db.list_users(self.app.conn):
            table.add_row(
                u["username"],
                "Admin" if u["is_admin"] else "Armorer",
                "Active" if u["active"] else "Deactivated",
                u["created_at"],
                key=str(u["id"]),
            )
        table.reset_sort_state()
        if previous is not None:
            table.move_cursor(row=table.get_row_index(str(previous["id"])))

    def _selected_user(self):
        table = self.query_one("#users_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return db.get_user(self.app.conn, int(row_key.value))

    def _set_message(self, error: str = "", status: str = "") -> None:
        self.query_one("#error", Label).update(error)
        self.query_one("#status", Label).update(status)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        self._set_message()
        if button_id == "back":
            self.app.pop_screen()
            return
        if button_id == "change_password":
            me = db.get_user(self.app.conn, self.app.current_user["id"])
            self.app.push_screen(
                SetPasswordModal(me, require_current=True),
                lambda ok: ok and self._set_message(status="Your password has been changed."),
            )
            return

        # Everything below is admin-only. The buttons are hidden for
        # non-admins, but check again rather than trusting that.
        if not self._is_admin():
            self._set_message(error="Only administrators can do that.")
            return
        if button_id == "add":
            self.app.push_screen(AddArmorerModal(), self._on_modal_result)
            return

        user = self._selected_user()
        if user is None:
            self._set_message(error="Select an account first.")
            return
        is_self = user["id"] == self.app.current_user["id"]

        if button_id == "reset_password":
            if is_self:
                self._set_message(error="Use 'Change My Password' for your own account.")
                return
            self.app.push_screen(
                SetPasswordModal(user, require_current=False),
                lambda ok: ok and self._set_message(status=f"Password reset for '{user['username']}'."),
            )
        elif button_id == "toggle_admin":
            if is_self:
                self._set_message(error="You can't change your own role.")
                return
            db.set_user_admin(self.app.conn, user["id"], not user["is_admin"])
            self._reload()
        elif button_id == "toggle_active":
            if is_self:
                self._set_message(error="You can't deactivate your own account.")
                return
            if user["active"]:
                self.app.push_screen(
                    ConfirmModal(
                        f"Deactivate '{user['username']}'? They will no longer be able to log in. "
                        "Their history is kept, and the account can be reactivated later.",
                        "&Deactivate",
                    ),
                    lambda ok: ok and self._set_active(user["id"], False),
                )
            else:
                self._set_active(user["id"], True)

    def _set_active(self, user_id: int, active: bool) -> None:
        db.set_user_active(self.app.conn, user_id, active)
        self._reload()

    def _on_modal_result(self, result: bool) -> None:
        if result:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()
