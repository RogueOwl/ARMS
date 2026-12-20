"""Settings of the computer itself, for dedicated ARMS systems.

Reading uses the ordinary command-line tools. Changes go through
`sudo arms-dedicated ...`, which is all the arms account may run as root (see
packaging/arms-dedicated). Everything here blocks on an external program, so
call it from a thread.
"""

from __future__ import annotations

import ipaddress
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from importlib import metadata
from pathlib import Path

from arms import backup, documents, mtp

USB_DIR = Path("/run/arms-usb")  # also in packaging/arms-dedicated
UPDATE_LOG = Path("/run/arms-update.log")  # this too


class CommandError(Exception):
    """A command failed; the message is fit to show to the user."""


@dataclass
class NetworkDevice:
    name: str
    is_wifi: bool
    state: str  # "connected", "unavailable", ...
    connection: str
    uuid: str  # of the connection; "" if there is none
    mac: str
    address: str  # with its prefix length, such as 192.168.1.50/24
    gateway: str
    dns: str
    automatic: bool


@dataclass
class WifiNetwork:
    ssid: str
    signal: int
    security: str  # as nmcli has it: "", "WPA2", "WPA2 WPA3", "WPA2 802.1X", ...


@dataclass
class UsbDrive:
    name: str  # such as sdb1
    label: str
    format: str
    phone: mtp.Phone | None = None  # if it's an Android phone instead


def is_dedicated() -> bool:
    """Whether this ARMS is the one on a dedicated system's own screen. Only
    that account has the rights needed here, so `arms-dedicated session` sets it."""
    return os.environ.get("ARMS_DEDICATED") == "1"


def _run(args: list[str], timeout: float = 30, stdin: str = "") -> str:
    """Run a command and return its output, or raise CommandError."""
    try:
        # LC_ALL: the output gets parsed. New session: no controlling terminal,
        # so nothing can ask for a password on top of the running TUI.
        result = subprocess.run(
            args, input=stdin.encode(), capture_output=True, timeout=timeout,
            env={**os.environ, "LC_ALL": "C.UTF-8", "LANGUAGE": "C"}, start_new_session=True,
        )  # fmt: skip
    except FileNotFoundError:
        raise CommandError(f"The '{args[0]}' command was not found on this computer.") from None
    except subprocess.TimeoutExpired:
        raise CommandError("The computer did not respond in time.") from None
    except OSError as exc:
        raise CommandError(f"Could not run '{args[0]}': {exc}") from None
    output = result.stdout.decode(errors="replace")
    if result.returncode != 0:
        raise CommandError(_error_message(result.stderr.decode(errors="replace") or output))
    return output


def _error_message(text: str) -> str:
    if "sudo:" in text:
        return (
            "ARMS isn't allowed to change this. An administrator can fix that from a Linux "
            "login with: sudo arms-dedicated enable"
        )
    if "NetworkManager is not running" in text:
        return "Network settings need NetworkManager, which isn't running on this computer."
    if "secrets were required" in text.lower():
        return "The Wi-Fi password was not accepted."
    lines = [re.sub("^error: ", "", line.strip(), flags=re.IGNORECASE) for line in text.splitlines()]
    return " ".join(line for line in lines if line and not line.startswith("Hint:")) or "That didn't work."


def _as_root(*args: str, timeout: float = 30, stdin: str = "") -> str:
    return _run(["sudo", "-n", "/usr/bin/arms-dedicated", *args], timeout, stdin)


def _check_not_updating() -> None:
    if is_updating():
        raise CommandError("Updates are still being installed. Try again in a few minutes.")


def shut_down() -> None:
    _check_not_updating()
    _run(["sudo", "-n", "/usr/bin/systemctl", "poweroff"])


def restart() -> None:
    _check_not_updating()
    _run(["sudo", "-n", "/usr/bin/systemctl", "reboot"])


# --- Overview ---


def overview(db_path: Path) -> list[tuple[str, str]]:
    """(label, value) pairs describing the computer. Leaves out whatever
    can't be found out, rather than failing."""
    rows = []
    try:
        rows.append(("ARMS version", metadata.version("arms-tui")))
    except metadata.PackageNotFoundError:
        pass  # running from the source code
    rows.append(("Computer name", platform.node()))
    try:
        rows.append(("Linux", platform.freedesktop_os_release()["PRETTY_NAME"]))
    except (OSError, KeyError):
        pass
    rows.append(("Network address", ", ".join(_addresses()) or "Not connected"))
    try:
        synced = _run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]).strip() == "yes"
        source = "set from the network" if synced else "not set from the network"
        rows.append(("Date and time", f"{datetime.now():%Y-%m-%d %H:%M} {current_timezone()} ({source})"))
    except CommandError:
        rows.append(("Date and time", f"{datetime.now():%Y-%m-%d %H:%M}"))
    try:
        disk = shutil.disk_usage(db_path.parent)
        rows.append(("Disk space", f"{disk.free / 1e9:.1f} GB free of {disk.total / 1e9:.1f} GB"))
    except OSError:
        pass
    try:
        minutes = int(float(Path("/proc/uptime").read_text().split()[0])) // 60
        rows.append(("Running for", f"{minutes // 1440} days, {minutes // 60 % 24} h {minutes % 60} min"))
    except (OSError, ValueError):
        pass
    return rows


def _addresses() -> list[str]:
    """Works without NetworkManager too."""
    try:
        links = json.loads(_run(["ip", "-j", "address", "show", "scope", "global"]) or "[]")
    except (CommandError, ValueError):
        return []
    return [
        f"{info['local']} ({link['ifname']})"
        for link in links
        for info in link.get("addr_info", [])
        if info.get("family") == "inet"
    ]


# --- Date and time ---


def current_timezone() -> str:
    return _run(["timedatectl", "show", "-p", "Timezone", "--value"]).strip()


def list_timezones() -> list[str]:
    return _run(["timedatectl", "list-timezones"]).split()


def set_timezone(name: str) -> None:
    _as_root("set-timezone", name)
    # A running program keeps using the timezone it started with, and ARMS
    # would go on recording dates in the old one.
    os.environ["TZ"] = name
    time.tzset()


def set_clock(when: str) -> None:
    """when: YYYY-MM-DD HH:MM"""
    _as_root("set-clock", when, timeout=60)


# --- Network ---


def _fields(line: str) -> list[str]:
    """Split a line of `nmcli -t`, where \\: and \\\\ are escapes."""
    return [re.sub(r"\\(.)", r"\1", field) for field in re.findall(r"(?:^|:)((?:\\.|[^:\\])*)", line)]


def network_devices() -> list[NetworkDevice]:
    """Wired and Wi-Fi devices. nmcli reports a change as done slightly before
    the device shows its new address, so this waits a moment for it."""
    for _ in range(6):
        devices = _read_devices()
        if not any(d.state == "deactivating" or (d.state == "connected" and not d.address) for d in devices):
            break
        time.sleep(0.5)
    return devices


def _read_devices() -> list[NetworkDevice]:
    devices = []
    for line in _run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]).splitlines():
        name, kind, state, connection = _fields(line)
        if kind not in ("ethernet", "wifi"):
            continue
        info: dict[str, list[str]] = {}
        wanted = "GENERAL.HWADDR,GENERAL.CON-UUID,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS"
        for detail in _run(["nmcli", "-t", "-e", "no", "-f", wanted, "device", "show", name]).splitlines():
            key, _, value = detail.partition(":")
            if value not in ("", "--"):
                info.setdefault(re.sub(r"\[\d+\]$", "", key), []).append(value)
        uuid = info.get("GENERAL.CON-UUID", [""])[0]
        method = "auto"
        if uuid:
            try:
                method = _run(["nmcli", "-g", "ipv4.method", "connection", "show", "uuid", uuid]).strip()
            except CommandError:
                pass  # gone since
        devices.append(
            NetworkDevice(
                name=name,
                is_wifi=kind == "wifi",
                state=state,
                connection=connection,
                uuid=uuid,
                mac=info.get("GENERAL.HWADDR", [""])[0],
                address=info.get("IP4.ADDRESS", [""])[0],
                gateway=info.get("IP4.GATEWAY", [""])[0],
                dns=", ".join(info.get("IP4.DNS", [])),
                automatic=method != "manual",
            )
        )
    return devices


def scan_wifi() -> list[WifiNetwork]:
    """Networks in range, strongest first, each name once."""
    best: dict[str, WifiNetwork] = {}
    for line in _as_root("wifi-scan", timeout=45).splitlines():
        ssid, signal, security = _fields(line)
        if not ssid:
            continue  # hidden
        network = WifiNetwork(ssid, int(signal or 0), security)
        if ssid not in best or network.signal > best[ssid].signal:
            best[ssid] = network
    return sorted(best.values(), key=lambda network: -network.signal)


def turn_on_wifi(country: str) -> None:
    country = country.strip().upper()
    if not re.fullmatch("[A-Z]{2}", country):
        raise CommandError("Enter the country as two letters, such as US.")
    _as_root("wifi-on", country, timeout=60)


def connect_wifi(ssid: str, password: str, network: WifiNetwork | None) -> None:
    """network: the scan result, or None if it wasn't found (it's hidden)."""
    if not ssid:
        raise CommandError("Select a network, or type its name.")
    if "\n" in ssid + password:
        raise CommandError("The name and password can't contain line breaks.")
    if network is None:
        security = "wpa-psk" if password else "open"
    else:
        kinds = set(network.security.split())
        if not kinds:
            security = "open"
        elif "802.1X" in kinds:
            raise CommandError("That network needs a user name or certificate, which ARMS can't set up.")
        elif kinds == {"WPA3"}:
            security = "sae"
        elif kinds & {"WPA1", "WPA2"}:
            security = "wpa-psk"
        else:
            raise CommandError(f"ARMS can't connect to this kind of network ({network.security}).")
    if security == "wpa-psk" and not 8 <= len(password.encode()) <= 64:
        raise CommandError("The password must have 8 to 63 characters.")
    if security == "sae" and not password:
        raise CommandError("Enter the password.")
    try:
        # Not as arguments, which other accounts and sudo's log could see.
        _as_root(
            "wifi-connect", security, "yes" if network is None else "no",
            timeout=90, stdin=f"{ssid}\n{password}\n",
        )  # fmt: skip
    except CommandError as exc:
        # All that NetworkManager says about a wrong password.
        if "Timeout expired" in str(exc):
            raise CommandError("Could not connect. Check the password, and that the signal is strong enough.") from None
        raise


def forget_wifi(device: str) -> None:
    _as_root("wifi-forget", device)


def set_automatic_address(device: str) -> None:
    _as_root("set-address", device, "auto", timeout=90)


def set_fixed_address(device: str, address: str, mask: str, gateway: str, dns: str) -> None:
    """mask: 255.255.255.0 or 24. gateway and dns may be blank; dns may list several."""
    try:
        interface = ipaddress.IPv4Interface(f"{address.strip()}/{mask.strip().lstrip('/')}")
    except ValueError:
        raise CommandError("Enter an address such as 192.168.1.50 and a mask such as 255.255.255.0.") from None
    network = interface.network
    if network.prefixlen < 31 and interface.ip in (network.network_address, network.broadcast_address):
        raise CommandError(f"{interface.ip} can't be used for a computer with that mask.")
    try:
        router = ipaddress.IPv4Address(gateway.strip()) if gateway.strip() else None
    except ValueError:
        raise CommandError("The gateway must be an address such as 192.168.1.1.") from None
    if router is not None and (router not in network or router == interface.ip):
        raise CommandError("The gateway must be another address on the same network.")
    try:
        servers = [str(ipaddress.IPv4Address(server)) for server in re.split(r"[,\s]+", dns.strip()) if server]
    except ValueError:
        raise CommandError("The DNS servers must be addresses such as 192.168.1.1, with commas between.") from None
    _as_root(
        "set-address", device, interface.with_prefixlen, str(router or ""), ",".join(servers), timeout=90
    )


# --- USB drives ---


def usb_drives() -> list[UsbDrive]:
    """Partitions on USB drives that the system isn't using itself."""
    columns = "NAME,TRAN,FSTYPE,LABEL,SIZE,MOUNTPOINT"
    drives = []
    for disk in json.loads(_run(["lsblk", "-J", "-o", columns]))["blockdevices"]:
        if disk["tran"] != "usb":
            continue
        parts = disk.get("children") or [disk]
        # USB_DIR: left over if ARMS was stopped halfway through a backup.
        if any(part["mountpoint"] not in (None, str(USB_DIR)) for part in _tree(disk)):
            continue
        for part in parts:
            if part["fstype"]:
                label = f"{part['label'] or 'USB drive'} ({part['size']}, {part['name']})"
                drives.append(UsbDrive(part["name"], label, part["fstype"]))
    return drives


def usb_drives_and_phones() -> list[UsbDrive]:
    """Everything that files can be saved to."""
    return usb_drives() + [
        UsbDrive(phone.interface, f"{phone.name} (phone)", "mtp", phone) for phone in mtp.phones()
    ]


def _tree(device: dict) -> list[dict]:
    return [device] + [below for child in device.get("children", []) for below in _tree(child)]


def back_up_to_usb(db_path: Path, drive: UsbDrive) -> str:
    """Returns the new file's name. The drive can be unplugged afterwards."""
    return _save_to_usb(drive, lambda folder: backup.manual_backup(db_path, folder))


def save_pdf_to_usb(data: bytes, stem: str, drive: UsbDrive) -> str:
    """Saves it as "<stem>.pdf", with a number added if there already is one.
    Returns the file's name. The drive can be unplugged afterwards."""
    stem = re.sub(r'[<>:"/\\|?*]', "-", stem)  # not allowed on FAT32 and exFAT
    if drive.phone:
        # Looking for a free name can take long, as phones list files slowly.
        stem += f"-{datetime.now():%H%M%S}"

    def save(folder: Path) -> Path:
        path = free_path(folder, stem)
        try:
            with path.open("xb") as file:
                try:
                    file.write(data)
                    file.flush()
                except OSError:
                    path.unlink(missing_ok=True)  # incomplete, such as on a full drive
                    raise
        except (OSError, ValueError) as exc:
            raise CommandError(f"Could not save: {getattr(exc, 'strerror', None) or exc}") from None
        return path

    return _save_to_usb(drive, save)


def free_path(folder: Path, stem: str) -> Path:
    """"<stem>.pdf" in that folder, or "<stem>-2.pdf" and so on if it's taken."""
    path = folder / f"{stem}.pdf"
    number = 2
    while path.exists():
        path = folder / f"{stem}-{number}.pdf"
        number += 1
    return path


def _save_to_usb(drive: UsbDrive, save: Callable[[Path], Path]) -> str:
    """save() gets a folder, and returns the file it made there."""
    if drive.phone:
        return _save_to_phone(drive.phone, save)
    _mount(drive)
    try:
        path = save(USB_DIR)
    except (backup.BackupError, CommandError) as exc:
        try:
            _as_root("usb-unmount", timeout=300)
        except CommandError:
            pass  # the first problem is the one to report
        raise CommandError(str(exc)) from None
    # Waits until everything is really written, which can take a while.
    _as_root("usb-unmount", timeout=300)
    return path.name


@dataclass
class UsbEntry:
    """A file or folder on a USB drive or phone, for browsing."""

    key: str  # where it is on the drive or phone, for usb_folder()
    name: str
    is_folder: bool
    size: int
    phone_entry: mtp.Entry | None = None


def open_usb(drive: UsbDrive) -> list[UsbEntry]:
    """Get a drive or phone ready to browse with usb_folder(), and list its top
    folder. A drive stays mounted until close_usb()."""
    if drive.phone:
        _as_root("phone-access")
    else:
        _mount(drive)
    try:
        return usb_top(drive)
    except CommandError:
        close_usb(drive)
        raise


def usb_top(drive: UsbDrive) -> list[UsbEntry]:
    """The top folder of a drive or phone that open_usb() got ready. On a phone
    with an SD card, that's its two storages."""
    if not drive.phone:
        return usb_folder(drive, None)
    try:
        storages = mtp.storages(drive.phone)
    except mtp.MtpError as exc:
        raise CommandError(str(exc)) from None
    if len(storages) > 1:
        return [_phone_entry(storage) for storage in storages]
    return usb_folder(drive, _phone_entry(storages[0]))


def close_usb(drive: UsbDrive) -> None:
    """Afterwards, the drive can be unplugged."""
    if not drive.phone:
        _as_root("usb-unmount", timeout=300)


def usb_folder(drive: UsbDrive, folder: UsbEntry | None) -> list[UsbEntry]:
    """The folders and PDFs in a folder (None: the top one), folders first.
    Hidden ones, such as other systems' .Trashes, are left out."""
    if drive.phone:
        try:
            entries = [_phone_entry(entry) for entry in mtp.list_folder(drive.phone, folder.phone_entry)]
        except mtp.MtpError as exc:
            raise CommandError(str(exc)) from None
    else:
        path = _on_drive(folder.key if folder else "")
        entries = []
        try:
            with os.scandir(path) as listing:
                for item in listing:
                    is_folder = item.is_dir(follow_symlinks=False)
                    if is_folder or item.is_file(follow_symlinks=False):
                        size = 0 if is_folder else item.stat(follow_symlinks=False).st_size
                        key = (path / item.name).relative_to(USB_DIR.resolve()).as_posix()
                        entries.append(UsbEntry(key, item.name, is_folder, size))
        except OSError as exc:
            raise CommandError(f"Could not open that folder: {exc.strerror or exc}") from None
    entries = [
        entry for entry in entries
        if not entry.name.startswith(".") and (entry.is_folder or entry.name.lower().endswith(".pdf"))
    ]  # fmt: skip
    return sorted(entries, key=lambda entry: (not entry.is_folder, entry.name.casefold()))


def _phone_entry(entry: mtp.Entry) -> UsbEntry:
    return UsbEntry(f"{entry.storage}/{entry.handle}", entry.name, entry.is_folder, entry.size, entry)


def _on_drive(key: str) -> Path:
    root = USB_DIR.resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise CommandError("That isn't on the drive.")
    return path


def import_from_usb(drive: UsbDrive, files: list[UsbEntry], folder: Path) -> list[Path]:
    """Import these PDFs, as listed by usb_folder(), into the documents folder.
    Returns the new files. Leaves the drive open."""
    try:
        if drive.phone:
            with tempfile.TemporaryDirectory() as temp:
                fetched = mtp.fetch_entries(drive.phone, [file.phone_entry for file in files], Path(temp))
                return _import_all(list(zip(fetched, [file.name for file in files])), folder)
        paths = [_on_drive(file.key) for file in files]
        # Anything else is gone since it was listed.
        return _import_all([(path, path.name) for path in paths if path.is_file()], folder)
    except (mtp.MtpError, documents.DocumentError) as exc:
        raise CommandError(str(exc)) from None


def _import_all(files: list[tuple[Path, str]], folder: Path) -> list[Path]:
    """Import (file, name) pairs, or none of them if one won't do."""
    if not files:
        raise CommandError("Those PDFs aren't there any more. Choose Look Again.")
    for path, name in files:
        documents.check_file(path, name)
    return [documents.import_file(path, folder, name) for path, name in files]


def _mount(drive: UsbDrive) -> None:
    if drive.format not in ("vfat", "exfat"):
        raise CommandError("That drive can't be used. Format it as FAT32 or exFAT on another computer first.")
    _as_root("usb-mount", drive.name, timeout=60)


def _save_to_phone(phone: mtp.Phone, save: Callable[[Path], Path]) -> str:
    _as_root("phone-access")
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = save(Path(folder))
            mtp.send_file(phone, path)
    except (backup.BackupError, mtp.MtpError, OSError) as exc:
        raise CommandError(str(exc)) from None
    return f"{path.name} in the phone's Download folder"


# --- Updates ---


def is_updating() -> bool:
    return _unit_state("arms-update.service") in ("active", "activating", "deactivating")


def _unit_state(unit: str) -> str:
    """"active", "inactive", ... or "" if there's no such unit."""
    output = _run(["systemctl", "show", "-p", "LoadState", "-p", "ActiveState", unit])
    state = dict(line.partition("=")[::2] for line in output.splitlines())
    return state.get("ActiveState", "") if state.get("LoadState") != "not-found" else ""


def start_linux_update() -> None:
    """Returns once it has started; see update_progress()."""
    _as_root("update-linux")


def start_arms_update(db_path: Path, drive: UsbDrive) -> None:
    """Install the ARMS package on a USB drive or phone. Returns once it has started."""
    # The new version may change the database when it first starts.
    try:
        backup.manual_backup(db_path, backup.backup_dir(db_path))
    except backup.BackupError as exc:
        raise CommandError(str(exc)) from None
    _as_root("update-arms", drive.name, timeout=300)  # phones list their files slowly


def update_progress() -> tuple[str, str]:
    """(state, message). state is "running", "done", "nothing" (there were no
    updates) or "failed"."""
    running = is_updating()  # before reading, so that a finished log is complete
    try:
        text = UPDATE_LOG.read_text(errors="replace")
    except OSError:
        text = ""
    lines = [line.strip() for line in re.split(r"[\r\n]+", text) if line.strip()]
    result = ""
    if lines and lines[-1].startswith("ARMS-UPDATE: "):
        result = lines.pop().partition(": ")[2]
    last = lines[-1] if lines else ""
    if running:
        return "running", last
    if result in ("done", "nothing"):
        return result, ""
    errors = [re.sub(r"^(E|error): *", "", line) for line in lines if re.match(r"(E|error):", line)]
    return "failed", (errors[-1] if errors else last) or "The update was interrupted."


# --- Remote login ---


def ssh_state() -> bool | None:
    """Whether the SSH server is on, or None if it isn't installed."""
    states = [_unit_state(f"{name}.{kind}") for name in ("ssh", "sshd") for kind in ("service", "socket")]
    if not any(states):
        return None
    return "active" in states


def set_ssh(on: bool) -> None:
    _as_root("set-ssh", "on" if on else "off", timeout=60)
