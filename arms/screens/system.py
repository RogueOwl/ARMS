"""System menu of a dedicated ARMS computer: network, clock, USB backup, power.

Only reachable when ARMS runs as the computer's main screen (see
system.is_dedicated()). Any armorer can use it except for the network settings,
which are for administrators.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime

from rich.markup import escape
from rich.text import Text

from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, OptionList, Select, Static

from arms import documents, system
from arms.button import Button
from arms.screens.armorers import ConfirmModal
from arms.screens.file_browser import HELP, BrowserTable, FolderBrowsing
from arms.selectable import CheckableDataTable, show_count
from arms.sortable import SortableDataTable

_MAX_SUGGESTIONS = 50


class _SystemActions:
    """For screens with a #system_error label that run commands from arms.system."""

    def _set_error(self, message: str) -> None:
        self.query_one("#system_error", Label).update(message)

    def _set_busy(self, busy: bool) -> None:
        # Until the command finishes, a second press would repeat it.
        for button in self.query(".actions Button"):
            button.disabled = busy

    async def _perform(self, message: str, function, *args):
        """Run function in a thread. Returns (worked, result)."""
        focused = self.focused
        self._set_error(message)
        self._set_busy(True)
        try:
            result = await asyncio.to_thread(function, *args)
        except system.CommandError as exc:
            self._set_error(str(exc))
            return False, None
        else:
            self._set_error("")
            return True, result
        finally:
            self._set_busy(False)
            if focused is not None and self.focused is None:
                focused.focus()  # disabling the pressed button dropped focus


class SystemScreen(_SystemActions, Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("Looking up this computer's details...", id="overview", classes="stats", markup=False)
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions compact"):
                yield Button("&Network...", id="network")
                yield Button("&Date and Time...", id="clock")
                yield Button("Back Up to &USB...", id="usb_backup")
                yield Button("U&pdates...", id="updates")
            with Horizontal(classes="actions compact"):
                yield Button("Re&commended Packages...", id="packages")
                yield Button("&Restart", id="restart", variant="warning")
                yield Button("&Shut Down", id="shut_down", variant="error")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        for button_id in ("network", "updates", "packages"):
            self.query_one(f"#{button_id}").display = self._is_admin()
        self.query_one("#network" if self._is_admin() else "#clock", Button).focus()

    def on_screen_resume(self) -> None:
        self.run_worker(self._load(), group="load", exclusive=True)

    async def _load(self) -> None:
        rows = await asyncio.to_thread(system.overview, self.app.db_path)
        width = max(len(label) for label, _ in rows) + 2
        self.query_one("#overview", Static).update(
            "\n".join(f"{label + ':':<{width}}{value}" for label, value in rows)
        )

    def _is_admin(self) -> bool:
        user = self.app.current_user
        return bool(user and user.get("is_admin"))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        self._set_error("")
        if button_id == "back":
            self.app.pop_screen()
        elif button_id in ("network", "updates", "packages"):
            # Hidden for others, but check again rather than trusting that.
            if not self._is_admin():
                self._set_error("Only administrators can do that.")
                return
            screens = {"network": NetworkScreen, "updates": UpdateModal, "packages": PackagesModal}
            self.app.push_screen(screens[button_id]())
        elif button_id == "clock":
            self.app.push_screen(ClockModal())
        elif button_id == "usb_backup":
            self.app.push_screen(UsbBackupModal())
        elif button_id == "restart":
            self._confirm("Restart the computer now?", "&Restart", "Restarting...", system.restart)
        elif button_id == "shut_down":
            self._confirm("Shut down the computer now?", "&Shut Down", "Shutting down...", system.shut_down)

    def _confirm(self, question: str, label: str, message: str, function) -> None:
        self.app.push_screen(
            ConfirmModal(question, label),
            lambda ok: ok and self.run_worker(self._power(message, function)),
        )

    async def _power(self, message: str, function) -> None:
        worked, _ = await self._perform(message, function)
        if worked:
            self._set_error(message)  # it takes a few seconds

    def action_go_back(self) -> None:
        self.app.pop_screen()


class ClockModal(_SystemActions, ModalScreen[None]):
    def __init__(self) -> None:
        super().__init__()
        self._timezones: list[str] = []
        self._timezone = ""  # the current one
        self._shown_time = ""

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight"):
            yield Static("Date and Time", classes="stats")
            yield Label("Date and time (YYYY-MM-DD HH:MM):")
            yield Input(id="when")
            yield Label("Timezone (type a city to search):")
            yield Input(id="timezone")
            yield OptionList(id="timezone_suggestions")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Save", variant="primary", id="save")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#timezone_suggestions").display = False
        self._show_time()
        self.query_one("#when", Input).focus()
        self.run_worker(self._load())

    def _show_time(self) -> None:
        self._shown_time = f"{datetime.now():%Y-%m-%d %H:%M}"
        self.query_one("#when", Input).value = self._shown_time

    async def _load(self) -> None:
        worked, result = await self._perform(
            "", lambda: (system.current_timezone(), system.list_timezones())
        )
        if worked:
            self._timezone, self._timezones = result
            self.query_one("#timezone", Input).value = self._timezone

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "timezone":
            return
        words = event.value.casefold().replace("_", " ").split()
        matches = []
        if words and event.value not in self._timezones:
            matches = [
                name for name in self._timezones
                if all(word in name.casefold().replace("_", " ") for word in words)
            ][:_MAX_SUGGESTIONS]  # fmt: skip
        suggestions = self.query_one("#timezone_suggestions", OptionList)
        suggestions.clear_options()
        suggestions.add_options(matches)
        suggestions.display = bool(matches)
        if matches:
            self.call_after_refresh(suggestions.scroll_visible, animate=False)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        timezone = self.query_one("#timezone", Input)
        timezone.value = str(event.option.prompt)
        timezone.focus()

    def on_key(self, event: events.Key) -> None:
        # Down from the timezone box enters its suggestions; Up from the first goes back.
        suggestions = self.query_one("#timezone_suggestions", OptionList)
        timezone = self.query_one("#timezone", Input)
        if not suggestions.display:
            return
        if event.key == "down" and self.focused is timezone:
            suggestions.focus()
            suggestions.highlighted = 0
        elif event.key == "up" and self.focused is suggestions and suggestions.highlighted in (0, None):
            timezone.focus()
        else:
            return
        event.stop()
        event.prevent_default()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss()
        elif event.button.id == "save":
            self._save()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not self.query_one("#save", Button).disabled:
            self._save()

    def _save(self) -> None:
        when = self.query_one("#when", Input).value.strip()
        timezone = self.query_one("#timezone", Input).value.strip()
        if timezone != self._timezone and timezone not in self._timezones:
            self._set_error("Pick a timezone from the list.")
            return
        self.run_worker(self._apply(when, timezone))

    async def _apply(self, when: str, timezone: str) -> None:
        # The timezone first, since the time is meant to be in the new one.
        if timezone != self._timezone:
            worked, _ = await self._perform("Saving...", system.set_timezone, timezone)
            if not worked:
                return
            self._timezone = timezone
        # Left alone, the time shown is a few seconds old by now - or, after a
        # timezone change, hours off.
        if when != self._shown_time:
            worked, _ = await self._perform("Saving...", system.set_clock, when)
            if not worked:
                return
        self.app.notify(f"It's now {datetime.now():%Y-%m-%d %H:%M}.", markup=False)
        self.dismiss()


class _UsbSaveModal(_SystemActions, ModalScreen[bool]):
    """Picks a USB drive or Android phone and saves something to it.
    Subclasses set these and define save(), which runs in a thread and returns
    the new file's name."""

    explanation = ""
    button = "&Save"
    progress = "Saving. Don't unplug it yet..."

    def save(self, drive: system.UsbDrive) -> str:
        raise NotImplementedError

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box"):
            yield Static(
                f"{self.explanation}\n\nFor an Android phone, unlock it and choose File transfer in its "
                "USB notification, then choose Look Again.",
                classes="stats",
                markup=False,
            )
            yield Select([], id="drive", prompt="No USB drive or phone found")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button(self.button, variant="primary", id="save_to_usb")
                yield Button("&Look Again", id="look_again")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self._drives: dict[str, system.UsbDrive] = {}
        self.run_worker(self._load())

    async def _load(self) -> None:
        worked, drives = await self._perform("", system.usb_drives_and_phones)
        if not worked:
            return
        self._drives = {drive.name: drive for drive in drives}
        select = self.query_one("#drive", Select)
        select.prompt = "Select a USB drive or phone" if drives else "No USB drive or phone found"
        select.set_options([(Text(drive.label), drive.name) for drive in drives])
        if len(drives) == 1:
            select.value = drives[0].name
        self.query_one("#save_to_usb" if drives else "#look_again", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "look_again":
            self.run_worker(self._load())
        elif event.button.id == "save_to_usb":
            select = self.query_one("#drive", Select)
            if select.is_blank():
                self._set_error("Plug in a USB drive or phone, then choose Look Again.")
                return
            self.run_worker(self._save(self._drives[select.value]))

    async def _save(self, drive: system.UsbDrive) -> None:
        worked, name = await self._perform(self.progress, self.save, drive)
        if worked:
            self.app.notify(f"Saved {name}. You can unplug it now.", timeout=15, markup=False)
            self.dismiss(True)


class UsbBackupModal(_UsbSaveModal):
    explanation = (
        "Copy the database to a USB drive or phone. It holds the roster and everything else "
        "in ARMS, so keep the copy somewhere safe."
    )
    button = "Back &Up"
    progress = "Backing up. Don't unplug it yet..."

    def save(self, drive: system.UsbDrive) -> str:
        return system.back_up_to_usb(self.app.db_path, drive)


class UsbPdfModal(_UsbSaveModal):
    def __init__(self, data: bytes, stem: str) -> None:
        super().__init__()
        self.data = data
        self.stem = stem
        self.explanation = f"Save {stem}.pdf to a USB drive or phone, to open or print it there."

    def save(self, drive: system.UsbDrive) -> str:
        return system.save_pdf_to_usb(self.data, self.stem, drive)


class UsbImportModal(FolderBrowsing, _SystemActions, ModalScreen[bool]):
    """Imports PDFs from a USB drive or an Android phone into the documents
    folder, browsing its folders. A drive stays mounted from when it's picked
    until it's left: by importing, cancelling, picking another or Look Again.
    PDFs can be ticked in several folders; with none ticked, the highlighted
    one is imported."""

    def __init__(self, folder) -> None:
        super().__init__()
        self.folder = folder
        self._drives: dict[str, system.UsbDrive] = {}
        self._open: system.UsbDrive | None = None
        # Folders from the top down to the one shown; None is the top.
        self._trail: list[system.UsbEntry | None] = []
        self._reset_browsing()

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight", id="file_browser"):
            yield Static(id="usb_help", classes="stats", markup=False)
            yield Select([], id="drive", prompt="No USB drive or phone found")
            yield Label("", id="browse_where", markup=False)
            yield BrowserTable(id="browse_files", cursor_type="row")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Import", variant="primary", id="import_pdfs")
                yield Button("&Look Again", id="look_again")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#browse_files", DataTable).add_columns("Sel", "Name", "Size")
        self._show(None, [])
        self.run_worker(self._load(), group="usb", exclusive=True)

    def on_unmount(self) -> None:
        # Closed without Cancel, such as by logging out when idle.
        if self._open is not None and not self._open.phone:
            drive, self._open = self._open, None
            threading.Thread(target=_close_quietly, args=(drive,)).start()

    async def _close(self) -> None:
        if self._open is not None:
            drive, self._open = self._open, None
            await self._perform("", system.close_usb, drive)

    async def _load(self) -> None:
        await self._close()
        self._reset_browsing()
        self._show(None, [])
        worked, drives = await self._perform("", system.usb_drives_and_phones)
        if not worked:
            return
        self._drives = {drive.name: drive for drive in drives}
        select = self.query_one("#drive", Select)
        select.prompt = "Select a USB drive or phone" if drives else "No USB drive or phone found"
        with self.prevent(Select.Changed):
            select.set_options([(Text(drive.label), drive.name) for drive in drives])
        if len(drives) == 1:
            select.value = drives[0].name  # opens it, through on_select_changed
        else:
            self.query_one("#drive" if drives else "#look_again").focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "drive":
            drive = None if event.select.is_blank() else self._drives[event.value]
            self.run_worker(self._open_drive(drive), group="usb", exclusive=True)

    async def _open_drive(self, drive: system.UsbDrive | None) -> None:
        await self._close()
        self._reset_browsing()
        self._show(None, [])
        if drive is None:
            return
        message = "Opening the phone..." if drive.phone else "Opening the drive..."
        worked, entries = await self._perform(message, system.open_usb, drive)
        if worked:
            self._open = drive
            self._trail = [None]
            self._show(drive, entries)

    def on_browser_table_opened(self, event: BrowserTable.Opened) -> None:
        if self._open is None:
            return
        if event.key == BrowserTable.UP:
            trail = self._trail[:-1]
        else:
            trail = self._trail + [self._entries[event.key]]
        self.run_worker(self._go(self._open, trail), group="usb", exclusive=True)

    async def _go(self, drive: system.UsbDrive, trail: list[system.UsbEntry | None]) -> None:
        if trail[-1] is None:
            worked, entries = await self._perform("Opening...", system.usb_top, drive)
        else:
            worked, entries = await self._perform("Opening...", system.usb_folder, drive, trail[-1])
        if worked and drive is self._open:
            came_from = self._trail[-1] if len(trail) < len(self._trail) else None
            self._trail = trail
            self._show(drive, entries, came_from)

    def _show(
        self,
        drive: system.UsbDrive | None,
        entries: list[system.UsbEntry],
        highlight: system.UsbEntry | None = None,
    ) -> None:
        """highlight: the folder just left, to land on it."""
        table = self.query_one("#browse_files", BrowserTable)
        help_text = self.query_one("#usb_help", Static)
        where = self.query_one("#browse_where", Label)
        table.display = where.display = drive is not None
        if drive is None:
            self._entries = {}
            help_text.update(
                "Import PDFs from a USB drive or an Android phone. For a phone, unlock it and choose "
                "File transfer in its USB notification, then Look Again."
            )
            self._update_count()
            return
        help_text.update(f"{HELP} Leave it plugged in until you import or cancel.")
        names = [entry.name for entry in self._trail if entry is not None]
        where.update(f"{drive.label}: /{'/'.join(names)}")
        self._fill(entries, len(self._trail) > 1, highlight.key if highlight else None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.run_worker(self._cancel())
        elif event.button.id == "look_again":
            self.run_worker(self._load(), group="usb", exclusive=True)
        elif event.button.id == "import_pdfs":
            files = self._chosen()
            if self._open is None or not files:
                self._set_error(
                    "Tick the PDFs to import with Space." if self._open
                    else "Plug in a USB drive or phone with PDFs on it, then choose Look Again."
                )  # fmt: skip
                return
            # Not exclusive: nothing may cancel it halfway.
            self.run_worker(self._import(self._open, files))

    async def _cancel(self) -> None:
        await self._close()
        self.dismiss(False)

    def _set_busy(self, busy: bool) -> None:
        super()._set_busy(busy)
        self.query_one("#drive", Select).disabled = busy
        self.query_one("#browse_files").disabled = busy

    async def _import(self, drive: system.UsbDrive, files: list[system.UsbEntry]) -> None:
        worked, imported = await self._perform(
            "Importing. Don't unplug it yet...", system.import_from_usb, drive, files, self.folder
        )
        if worked:
            await self._close()
            self.app.notify(
                f"{documents.import_message(imported)} You can unplug it now.", timeout=15, markup=False
            )
            self.dismiss(True)


def _close_quietly(drive: system.UsbDrive) -> None:
    try:
        system.close_usb(drive)
    except system.CommandError:
        pass  # the drive was unplugged, most likely; it's unmounted next time anyway


class _InstallModal(_SystemActions, ModalScreen[None]):
    """Follows what arms-dedicated is installing, in #update_text."""

    async def _follow(self) -> tuple[str, str]:
        """Returns system.update_progress()'s answer once it's finished."""
        self._set_busy(True)
        self._set_error("")
        while True:
            try:
                state, message = await asyncio.to_thread(system.update_progress)
            except system.CommandError as exc:
                state, message = "running", str(exc)
            if state != "running":
                break
            self.query_one("#update_text", Static).update(
                f"Installing. This can take a while. Don't turn off the computer.\n\n{message[:100]}"
            )
            await asyncio.sleep(1)
        self._set_busy(False)
        return state, message


class PackagesModal(_InstallModal):
    """Installs packages that parts of ARMS need, from the internet. Which ones
    is up to arms-dedicated, as this runs with the rights of the arms account."""

    def __init__(self) -> None:
        super().__init__()
        self._missing: set[str] = set()

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box", id="packages_box"):
            yield Static("", id="update_text", classes="stats", markup=False)
            yield CheckableDataTable(id="packages_table", cursor_type="row")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Install", variant="primary", id="install")
                yield Button("&Restart Now", variant="primary", id="restart")
                yield Button("&Close", id="close")

    def on_mount(self) -> None:
        table = self.query_one("#packages_table", CheckableDataTable)
        table.add_columns("Sel", "For", "Not installed yet")
        table.focus()
        self.query_one("#restart").display = False
        self.run_worker(self._load())

    async def _load(self, text: str = "") -> None:
        worked, extras = await self._perform("", system.extras)
        if not worked:
            self.query_one("#install", Button).disabled = True
            return
        self._missing = {extra.key for extra in extras if extra.missing}
        table = self.query_one("#packages_table", CheckableDataTable)
        table.load_rows(
            (("", extra.name, self._describe(extra.missing)), extra.key, "")
            for extra in extras
        )
        table.set_checked(self._missing)
        if not text:
            text = (
                "Parts of ARMS need other packages, which come from the internet. Space ticks what to install."
                if self._missing
                else "All recommended packages are installed."
            )
        self.query_one("#update_text", Static).update(text)

    @staticmethod
    def _describe(missing: list[str]) -> str:
        if not missing:
            return "Nothing, it's ready"
        # All of them wouldn't fit on an 80-column terminal.
        return missing[0] + (f" and {len(missing) - 1} more" if len(missing) > 1 else "")

    def _chosen(self) -> list[str]:
        return sorted(self.query_one("#packages_table", CheckableDataTable).checked & self._missing)

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        show_count(self.query_one("#install", Button), "&Install", len(self._chosen()))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "close":
            self.dismiss()
        elif event.button.id == "restart":
            self.run_worker(self._perform("Restarting...", system.restart))
        elif event.button.id == "install":
            chosen = self._chosen()
            if chosen:
                self.run_worker(self._install(chosen))
            else:
                self._set_error("Tick something that isn't installed yet.")

    async def _install(self, chosen: list[str]) -> None:
        worked, _ = await self._perform("Starting...", system.start_installing_extras, chosen)
        if not worked:
            return
        table = self.query_one("#packages_table")
        table.display = False
        state, message = await self._follow()
        table.display = True
        if state != "done":
            await self._load("The packages could not be installed.")
            self._set_error(message)
            self.query_one("#close").focus()
        elif "printing" in chosen:
            # The arms account may only manage printers from its next login.
            await self._load("The packages are installed. Restart the computer before adding a printer.")
            self.query_one("#restart").display = True
            self.query_one("#restart").focus()
        else:
            await self._load("The packages are installed and ready to use.")
            self.query_one("#close").focus()


class UpdateModal(_InstallModal):
    """Installs Linux updates from the internet, or a new ARMS from a USB
    drive or phone. Can't be closed while that runs, or after ARMS was
    replaced: this one would then load parts of the new version as screens are
    opened. must_stay_open keeps ArmsApp from logging out then."""

    must_stay_open = False

    def __init__(self) -> None:
        super().__init__()
        self._drives: dict[str, system.UsbDrive] = {}

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box"):
            yield Static(
                "Linux updates come from the internet. To update ARMS, copy its new package to a "
                "USB drive, or download it on an Android phone. Plug it in and choose Look Again. "
                "A phone must be unlocked and set to File transfer in its USB notification.",
                id="update_text",
                classes="stats",
                markup=False,
            )
            yield Select([("Linux updates", "linux")], value="linux", allow_blank=False, id="source")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Install", variant="primary", id="install")
                yield Button("&Restart Now", variant="primary", id="restart")
                yield Button("&Look Again", id="look_again")
                yield Button("&Close", id="close")

    def on_mount(self) -> None:
        self.query_one("#restart").display = False
        self.run_worker(self._load())

    async def _load(self) -> None:
        worked, result = await self._perform("", lambda: (system.is_updating(), system.usb_drives_and_phones()))
        if not worked:
            return
        updating, drives = result
        if updating:  # ARMS was closed and opened again meanwhile
            await self._watch(is_arms=True)  # can't tell, so assume it
            return
        self._drives = {drive.name: drive for drive in drives}
        select = self.query_one("#source", Select)
        select.set_options(
            [("Linux updates", "linux")] + [(Text(f"ARMS, from {d.label}"), d.name) for d in drives]
        )
        select.value = drives[0].name if len(drives) == 1 else "linux"
        self.query_one("#install").focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "close":
            self.dismiss()
        elif button_id == "look_again":
            self.run_worker(self._load())
        elif button_id == "install":
            self.run_worker(self._install(self.query_one("#source", Select).value))
        elif button_id == "restart":
            self.run_worker(self._perform("Restarting...", system.restart))

    async def _install(self, source: str) -> None:
        if source == "linux":
            worked, _ = await self._perform("Starting...", system.start_linux_update)
        else:
            worked, _ = await self._perform(
                "Copying the package. Don't unplug it yet...",
                system.start_arms_update, self.app.db_path, self._drives[source],
            )  # fmt: skip
        if worked:
            await self._watch(is_arms=source != "linux")

    async def _watch(self, is_arms: bool) -> None:
        text = self.query_one("#update_text", Static)
        self.query_one("#source").display = False
        state, message = await self._follow()
        if state == "done":
            text.update("The updates are installed. Restart the computer to finish.")
            self.query_one("#install").display = False
            self.query_one("#look_again").display = False
            self.query_one("#close").display = not is_arms
            self.must_stay_open = is_arms
            self.query_one("#restart").display = True
            self.query_one("#restart").focus()
            return
        self.query_one("#source").display = True
        self.query_one("#close").focus()
        if state == "nothing":
            text.update("Linux is up to date.")
        else:
            text.update("The update didn't work.")
            self._set_error(message)


class NetworkScreen(_SystemActions, Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def __init__(self) -> None:
        super().__init__()
        self._devices: dict[str, system.NetworkDevice] = {}
        self._ssh: bool | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static("This computer's network connections.", id="network_text", classes="stats")
            yield SortableDataTable(id="network_table", cursor_type="row")
            yield Label("", id="system_error", classes="error", markup=False)
            # Two rows: six buttons in one run off an 80-column terminal.
            with Horizontal(classes="actions"):
                yield Button("&Wi-Fi...", id="wifi", variant="primary")
                yield Button("&Address...", id="address")
                yield Button("&Forget Wi-Fi", id="forget")
            with Horizontal(classes="actions"):
                yield Button("&Refresh", id="refresh")
                yield Button("Turn On &SSH", id="ssh")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#network_table", DataTable)
        table.add_columns("Type", "Status", "Network", "Address", "Set", "Gateway", "DNS", "MAC Address")
        table.focus()
        self.run_worker(self._load())

    async def _load(self) -> None:
        try:
            self._ssh = await asyncio.to_thread(system.ssh_state)
        except system.CommandError:
            self._ssh = None
        state = {True: "on", False: "off", None: "not installed"}[self._ssh]
        self.query_one("#network_text", Static).update(
            f"This computer's network connections. Remote login (SSH) is {state}."
        )
        button = self.query_one("#ssh", Button)
        button.display = self._ssh is not None
        button.label = "Turn Off &SSH" if self._ssh else "Turn On &SSH"
        worked, devices = await self._perform("", system.network_devices)
        if worked:
            self._show(devices)

    def _show(self, devices: list[system.NetworkDevice]) -> None:
        table = self.query_one("#network_table", SortableDataTable)
        previous = self._selected()
        self._devices = {device.name: device for device in devices}
        table.load_rows(
            (
                (
                    "Wi-Fi" if device.is_wifi else "Wired",
                    device.state.capitalize(),
                    escape(device.connection),
                    device.address,
                    ("Automatic" if device.automatic else "Fixed") if device.uuid else "",
                    device.gateway,
                    device.dns,
                    device.mac,
                ),
                device.name,
                device.name,
            )
            for device in devices
        )
        if previous is not None and previous.name in self._devices:
            table.move_cursor(row=table.get_row_index(previous.name))

    def _selected(self) -> system.NetworkDevice | None:
        table = self.query_one("#network_table", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return self._devices.get(row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "back":
            self.app.pop_screen()
            return
        self._set_error("")
        if button_id == "refresh":
            self.run_worker(self._load())
            return
        if button_id == "ssh":
            self._toggle_ssh()
            return
        if button_id == "wifi":
            wifi = [device for device in self._devices.values() if device.is_wifi]
            if not wifi:
                self._set_error("This computer has no Wi-Fi.")
                return
            is_off = all(device.state == "unavailable" for device in wifi)
            self.app.push_screen(WifiModal(is_off), self._on_modal_result)
            return
        device = self._selected()
        if device is None:
            self._set_error("No network connection selected.")
        elif button_id == "address":
            if device.is_wifi and not device.uuid:
                self._set_error("Connect to a Wi-Fi network first.")
                return
            self.app.push_screen(AddressModal(device), self._on_modal_result)
        elif button_id == "forget":
            if not device.is_wifi or not device.uuid:
                self._set_error("Select a Wi-Fi connection that's in use.")
                return
            self.app.push_screen(
                ConfirmModal(
                    f"Disconnect from '{escape(device.connection)}' and forget its password?", "&Forget"
                ),
                lambda ok: ok and self.run_worker(self._forget(device)),
            )

    def _toggle_ssh(self) -> None:
        if self._ssh:
            question, label = "Turn off remote login (SSH)? Anyone using it now may be cut off.", "&Turn Off"
        else:
            question = (
                "Turn on remote login (SSH)? Anyone on the network who knows the password of one of "
                "this computer's Linux accounts can then log in. ARMS accounts don't count."
            )
            label = "&Turn On"
        self.app.push_screen(
            ConfirmModal(question, label),
            lambda ok: ok and self.run_worker(self._set_ssh(not self._ssh)),
        )

    async def _set_ssh(self, on: bool) -> None:
        worked, _ = await self._perform("Saving...", system.set_ssh, on)
        if worked:
            await self._load()

    async def _forget(self, device: system.NetworkDevice) -> None:
        worked, _ = await self._perform("Disconnecting...", system.forget_wifi, device.name)
        if worked:
            await self._load()

    def _on_modal_result(self, _changed: bool) -> None:
        # Even after Cancel: a fixed address is saved although it didn't connect.
        self.run_worker(self._load())

    def action_go_back(self) -> None:
        self.app.pop_screen()


class WifiModal(_SystemActions, ModalScreen[bool]):
    def __init__(self, is_off: bool) -> None:
        super().__init__()
        self._is_off = is_off
        self._networks: dict[str, system.WifiNetwork] = {}

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight"):
            yield Static("Connect to Wi-Fi", classes="stats")
            yield Label("Wi-Fi is off. Country (two letters, such as US):", id="country_label")
            yield Input(id="country", max_length=2)
            yield Select([], id="network", prompt="Looking for networks...", disabled=True)
            yield Input(placeholder="Network name", id="ssid")
            yield Input(placeholder="Password (blank if it has none)", password=True, id="password")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Turn On", variant="primary", id="turn_on")
                yield Button("C&onnect", variant="primary", id="connect")
                yield Button("S&how Password", id="show_password")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self._update_fields()

    def _update_fields(self) -> None:
        """Ask for the country if Wi-Fi is off, and for a network otherwise."""
        for widget_id in ("country_label", "country", "turn_on"):
            self.query_one(f"#{widget_id}").display = self._is_off
        for widget_id in ("network", "ssid", "password", "connect", "show_password"):
            self.query_one(f"#{widget_id}").display = not self._is_off
        self.query_one("#country" if self._is_off else "#ssid", Input).focus()
        if not self._is_off:
            self.run_worker(self._scan())

    async def _scan(self) -> None:
        # Not _perform(): the buttons stay usable, for a name typed by hand.
        select = self.query_one("#network", Select)
        try:
            networks = await asyncio.to_thread(system.scan_wifi)
        except system.CommandError as exc:
            select.prompt = "Could not look for networks"
            self._set_error(str(exc))
            return
        if not networks:
            select.prompt = "None found - type the name below"
            return
        self._networks = {network.ssid: network for network in networks}
        select.prompt = "Networks found - select one"
        select.set_options(
            [(Text(f"{n.ssid} ({n.signal}%, {n.security or 'no password'})"), n.ssid) for n in networks]
        )
        select.disabled = False
        # Shift+Tab doesn't work on the Linux console, so it's hard to get back to.
        ssid = self.query_one("#ssid", Input)
        if self.focused is ssid and not ssid.value:
            select.focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        if not event.select.is_blank():
            self.query_one("#ssid", Input).value = str(event.value)
            self.query_one("#password", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "show_password":
            password = self.query_one("#password", Input)
            password.password = not password.password
            event.button.label = "S&how Password" if password.password else "&Hide Password"
        else:
            self._submit()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not self.query_one("#connect", Button).disabled:
            self._submit()

    def _submit(self) -> None:
        self.run_worker(self._turn_on() if self._is_off else self._connect())

    async def _turn_on(self) -> None:
        country = self.query_one("#country", Input).value
        worked, _ = await self._perform("Turning on Wi-Fi...", system.turn_on_wifi, country)
        if worked:
            self._is_off = False
            self._update_fields()

    async def _connect(self) -> None:
        ssid = self.query_one("#ssid", Input).value
        password = self.query_one("#password", Input).value
        worked, _ = await self._perform(
            "Connecting...", system.connect_wifi, ssid, password, self._networks.get(ssid)
        )
        if worked:
            self.app.notify(f"Connected to {ssid}.", markup=False)
            self.dismiss(True)


class AddressModal(_SystemActions, ModalScreen[bool]):
    _FIELDS = ("address", "mask", "gateway", "dns")

    def __init__(self, device: system.NetworkDevice) -> None:
        super().__init__()
        self.device = device

    def compose(self) -> ComposeResult:
        address, _, prefix = self.device.address.partition("/")
        with VerticalScroll(classes="form-box tight"):
            yield Static("Network Address", classes="stats")
            yield Select(
                [("Automatic (DHCP)", "auto"), ("Fixed address", "fixed")],
                value="auto" if self.device.automatic else "fixed",
                allow_blank=False,
                id="method",
            )
            yield Input(address, placeholder="Address (e.g. 192.168.1.50)", id="address")
            yield Input(prefix, placeholder="Mask (e.g. 255.255.255.0 or 24)", id="mask")
            yield Input(self.device.gateway, placeholder="Gateway (optional)", id="gateway")
            yield Input(self.device.dns, placeholder="DNS servers (optional)", id="dns")
            yield Label("", id="system_error", classes="error", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Save", variant="primary", id="save")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        self._show_fields()
        self.query_one("#method").focus()

    def _show_fields(self) -> None:
        for field in self._FIELDS:
            self.query_one(f"#{field}").display = self.query_one("#method", Select).value == "fixed"

    def on_select_changed(self, event: Select.Changed) -> None:
        self._show_fields()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "save":
            self.run_worker(self._save())

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if not self.query_one("#save", Button).disabled:
            self.run_worker(self._save())

    async def _save(self) -> None:
        if self.query_one("#method", Select).value == "auto":
            worked, _ = await self._perform("Saving...", system.set_automatic_address, self.device.name)
        else:
            values = [self.query_one(f"#{field}", Input).value for field in self._FIELDS]
            worked, _ = await self._perform(
                "Saving...", system.set_fixed_address, self.device.name, *values
            )
        if worked:
            self.app.notify("The network address was saved.")
            self.dismiss(True)
