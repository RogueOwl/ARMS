"""Main menu / summary screen shown after login."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Static

from arms import compliance, db, documents, publications, system
from arms.button import Button


class DashboardScreen(Screen):
    plain_shortcuts = True  # see arms/button.py

    BINDINGS = [
        ("q", "logout", "Log out"),
        Binding("up", "move_focus(0, -1)", show=False),
        Binding("down", "move_focus(0, 1)", show=False),
        Binding("left", "move_focus(-1, 0)", show=False),
        Binding("right", "move_focus(1, 0)", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(classes="panel", id="dashboard"):
            yield Static(id="summary", classes="stats")
            with Grid(classes="menu-grid"):
                yield Button("&Weapons", id="weapons")
                yield Button("Sign &Out", id="signout")
                yield Button("Sign &In", id="signin")
                yield Button("&Maintenance", id="maintenance")
                yield Button("Op&tics", id="optics")
                yield Button("M&AL", id="mal")
                yield Button("&Personnel", id="personnel")
                yield Button("DA &2062s", id="hand_receipts")
                yield Button("DA &3749s", id="weapon_cards")
                yield Button("SF &701/702", id="security_checks")
                yield Button("In&ventories", id="inventories")
                yield Button("&Documents", id="documents")
                yield Button("P&ublications", id="publications")
                yield Button("&Checklist", id="compliance")
                yield Button("A&rmorers", id="armorers")
                yield Button("&Branding", id="branding")
                yield Button("Pri&nters", id="printers")
                yield Button("Bac&kups", id="backups")
                if system.is_dedicated():
                    yield Button("&System", id="system")
                yield Button("&Log Out", id="logout", variant="error")
        yield Footer()

    def on_screen_resume(self) -> None:
        self._refresh_summary()

    def on_mount(self) -> None:
        self._refresh_summary()
        self.query_one(".menu-grid Button", Button).focus()

    def action_move_focus(self, dx: int, dy: int) -> None:
        """Arrow-key navigation over the menu grid.

        Left/right step through the buttons in reading order (wrapping onto
        the next/previous row); up/down jump a whole row. The column count is
        read from the grid's own `grid-size` style so it stays in sync with
        app.tcss.
        """
        grid = self.query_one(".menu-grid", Grid)
        buttons = list(grid.query(Button))
        if not buttons:
            return
        focused = self.focused
        if focused not in buttons:
            buttons[0].focus()
            return
        columns = grid.styles.grid_size_columns or 1
        index = buttons.index(focused)
        target = index + dx + dy * columns
        if dy and target >= len(buttons):
            # Moving down into a short last row: land on its last button
            # rather than doing nothing, unless we're already on the last row.
            if index // columns < (len(buttons) - 1) // columns:
                target = len(buttons) - 1
        if 0 <= target < len(buttons):
            buttons[target].focus()

    def _refresh_summary(self) -> None:
        conn = self.app.conn
        in_room = len(db.list_weapons(conn, status="in_arms_room"))
        signed_out = len(db.list_weapons(conn, status="signed_out"))
        in_maint = len(db.list_weapons(conn, status="in_maintenance"))
        total = in_room + signed_out + in_maint
        user = self.app.current_user["username"] if self.app.current_user else "?"
        count = db.count_overdue_signouts(conn)
        checks = self._count_overdue_checks()
        overdue = ""
        if count and checks:
            overdue = f"Overdue: {count} sign-out{'s' * (count > 1)}, {checks} check{'s' * (checks > 1)}"
        elif count or checks:
            overdue = f"Overdue sign-outs: {count}" if count else f"Overdue checks: {checks}"
        # On the first line, not one of its own: the menu just fits 80x24.
        overdue = f"  |  [b $error]{overdue}[/]" if overdue else ""
        self.query_one("#summary", Static).update(
            f"Logged in as [b]{user}[/b]{overdue}\n"
            f"Total weapons: {total}  |  In arms room: {in_room}  |  "
            f"Signed out: {signed_out}  |  In maintenance: {in_maint}"
        )

    def _count_overdue_checks(self) -> int:
        """Of the compliance checklist, if it can be opened."""
        folder = documents.documents_dir(self.app.db_path, publications.FOLDER)
        try:
            return compliance.unlock(folder).count_overdue(self.app.conn)
        except compliance.Locked:
            return 0

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "logout":
            self.app.logout()
            return

        from arms.screens.armorers import ArmorersScreen
        from arms.screens.backups import BackupsScreen
        from arms.screens.branding import BrandingScreen
        from arms.screens.compliance import ComplianceScreen
        from arms.screens.documents import DocumentsScreen
        from arms.screens.hand_receipts import HandReceiptsScreen
        from arms.screens.inventories import InventoriesScreen
        from arms.screens.mal import MALScreen
        from arms.screens.maintenance import MaintenanceScreen
        from arms.screens.optics import OpticsScreen
        from arms.screens.personnel import PersonnelScreen
        from arms.screens.printers import PrintersScreen
        from arms.screens.publications import PublicationsScreen
        from arms.screens.security_checks import SecurityChecksScreen
        from arms.screens.signin import SignInScreen
        from arms.screens.signout import SignOutScreen
        from arms.screens.system import SystemScreen
        from arms.screens.weapon_cards import WeaponCardsScreen
        from arms.screens.weapons import WeaponsScreen

        screens = {
            "weapons": WeaponsScreen,
            "signout": SignOutScreen,
            "signin": SignInScreen,
            "maintenance": MaintenanceScreen,
            "optics": OpticsScreen,
            "mal": MALScreen,
            "personnel": PersonnelScreen,
            "hand_receipts": HandReceiptsScreen,
            "weapon_cards": WeaponCardsScreen,
            "security_checks": SecurityChecksScreen,
            "inventories": InventoriesScreen,
            "documents": DocumentsScreen,
            "publications": PublicationsScreen,
            "compliance": ComplianceScreen,
            "armorers": ArmorersScreen,
            "branding": BrandingScreen,
            "printers": PrintersScreen,
            "backups": BackupsScreen,
            "system": SystemScreen,
        }
        screen_cls = screens.get(button_id)
        if screen_cls is not None:
            self.app.push_screen(screen_cls())

    def action_logout(self) -> None:
        self.app.logout()
