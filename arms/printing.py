"""Printing and printer setup through CUPS, using its command-line tools.

Everything here blocks on an external program, so call it from a thread.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass


class PrintError(Exception):
    """A CUPS command failed; the message is fit to show to the user."""


@dataclass
class Printer:
    name: str
    uri: str  # "" if CUPS found it on the network by itself, so nobody added it
    paused: bool
    is_default: bool


@dataclass
class Device:
    """A connected or network printer that could be added."""

    uri: str
    label: str


@dataclass
class Driver:
    model: str  # what `lpadmin -m` takes
    name: str


def _run(args: list[str], timeout: float, stdin: bytes = b"") -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        # These commands' output is translated otherwise, and gets parsed below.
        "LC_ALL": "C",
        # lpadmin and lpinfo live in sbin, which Debian leaves off a normal user's PATH.
        "PATH": os.environ.get("PATH", os.defpath) + os.pathsep + "/usr/sbin:/sbin",
    }
    # New session = no controlling terminal. Without that, CUPS tools that
    # want a password prompt for it on /dev/tty, right over the running TUI.
    return subprocess.run(
        args, input=stdin, capture_output=True, timeout=timeout, env=env, start_new_session=True
    )


def _run_checked(args: list[str], timeout: float = 30, stdin: bytes = b"") -> str:
    """Run a command and return its output, or raise PrintError."""
    try:
        result = _run(args, timeout, stdin)
    except FileNotFoundError:
        raise PrintError(f"The '{args[0]}' command was not found - install CUPS.") from None
    except subprocess.TimeoutExpired:
        raise PrintError("The print system did not respond.") from None
    except OSError as exc:
        raise PrintError(f"Could not run '{args[0]}': {exc}") from None
    if result.returncode != 0:
        raise PrintError(_error_message(result.stderr.decode(errors="replace")))
    return result.stdout.decode(errors="replace")


def _error_message(stderr: str) -> str:
    if re.search(r"forbidden|unauthorized|not authorized", stderr, re.IGNORECASE):
        return (
            "This Linux account may not manage printers. Add it to the lpadmin "
            "group (Debian) or wheel (Fedora, Arch), then log in again."
        )
    if "Unable to connect to server" in stderr or "Bad file descriptor" in stderr:
        return "The CUPS service isn't running on this computer."
    # lpadmin warns that drivers are deprecated even when that isn't the problem.
    lines = [line.strip() for line in stderr.splitlines() if "deprecated" not in line]
    return " ".join(filter(None, lines)) or "The print system rejected the request."


def list_printers() -> tuple[list[str], str | None]:
    """(printer names, the default one or None). Empty if CUPS isn't
    installed, isn't running, or has no printers."""
    try:
        listing = _run(["lpstat", "-e"], timeout=10)
        default = _run(["lpstat", "-d"], timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return [], None
    if listing.returncode != 0:
        return [], None
    printers = listing.stdout.decode(errors="replace").split()
    # "system default destination: NAME", or "no system default destination"
    _, _, name = default.stdout.decode(errors="replace").partition(": ")
    name = name.strip()
    return printers, name if name in printers else None


def print_pdf(
    data: bytes, printer: str, title: str, sides: str = "", page_ranges: str = "", copies: int = 1
) -> None:
    """Queue a PDF on a printer. Raises PrintError if CUPS won't take it.
    sides is a CUPS sides= value, such as one-sided; blank is the printer's
    default. page_ranges, such as 1 or 2-4, prints only those pages; blank
    prints them all."""
    options = ["-o", f"sides={sides}"] if sides else []
    if page_ranges:
        options += ["-o", f"page-ranges={page_ranges}"]
    if copies > 1:
        # Collated: each copy complete before the next one starts.
        options += ["-n", str(copies), "-o", "collate=true"]
    _run_checked(["lp", "-d", printer, "-t", title, *options], stdin=data)


def printer_details() -> list[Printer]:
    """Every printer, with what the Printers screen shows about it. Unlike
    list_printers(), raises PrintError if CUPS is missing or not running."""
    if "not running" in _run_checked(["lpstat", "-r"], timeout=10):
        raise PrintError("The CUPS service isn't running on this computer.")
    names, default = list_printers()
    if not names:
        return []  # with no printers, lpstat -v and -p count as failures
    uris = {}
    paused = set()
    try:
        for line in _run(["lpstat", "-v"], timeout=10).stdout.decode(errors="replace").splitlines():
            if match := re.match(r"device for (\S+): (.*)", line):
                uris[match[1]] = match[2]
        for line in _run(["lpstat", "-p"], timeout=10).stdout.decode(errors="replace").splitlines():
            if match := re.match(r"printer (\S+) disabled", line):
                paused.add(match[1])
    except (OSError, subprocess.TimeoutExpired):
        raise PrintError("The print system did not respond.") from None
    return [Printer(n, uris.get(n, ""), n in paused, n == default) for n in names]


def find_devices() -> list[Device]:
    """Look for printers that could be added. Takes several seconds."""
    devices = []
    # Each device is a "Device: uri = ..." line, then indented "key = value" ones.
    output = _run_checked(["lpinfo", "-l", "--timeout", "10", "-v"], timeout=40)
    for block in re.split(r"^Device: ", output, flags=re.MULTILINE)[1:]:
        fields = {}
        for line in block.splitlines():
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
        uri = fields.get("uri", "")
        # A bare scheme ("ipp") is a supported connection type, not a printer.
        if ":" not in uri or fields.get("class") == "file":
            continue
        model = fields.get("make-and-model", "")
        label = model if model not in ("", "Unknown") else fields.get("info", "")
        devices.append(Device(uri, f"{label} ({uri.partition(':')[0]})" if label else uri))
    return devices


def list_drivers() -> list[Driver]:
    drivers = []
    for line in _run_checked(["lpinfo", "-m"], timeout=60).splitlines():
        model, _, name = line.partition(" ")
        if name and model != "everywhere":  # that one is the driverless default
            drivers.append(Driver(model, name.strip()))
    return drivers


def normalize_uri(address: str) -> str:
    """Accept a plain host name or IP address as well as a full printer URI."""
    address = address.strip()
    if not address or re.search(r"\s", address):
        raise PrintError("Enter the printer's address, such as 192.168.1.50.")
    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:/", address):
        return address
    return f"ipp://{address}" if "/" in address else f"ipp://{address}/ipp/print"


def is_driverless(uri: str) -> bool:
    """Whether CUPS can set this connection up by asking the printer itself."""
    scheme = uri.partition(":")[0].lower()
    return scheme in ("ipp", "ipps") or (scheme == "dnssd" and "._ipp" in uri)


def add_printer(name: str, uri: str, model: str | None) -> None:
    """Add a printer. model is a Driver.model, or None for a driverless one."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,126}", name):
        raise PrintError("Use only letters, digits, and _ . - in the name (no spaces).")
    if model is None and not is_driverless(uri):
        raise PrintError("This kind of connection needs a driver - type the printer's model.")
    # lpadmin silently changes an existing printer instead of refusing. CUPS
    # names ignore case.
    if name.casefold() in (existing.name.casefold() for existing in printer_details()):
        raise PrintError(f"There is already a printer named {name}.")
    try:
        _run_checked(
            # retry-job: the usual policy pauses the printer after one failed job.
            ["lpadmin", "-p", name, "-v", uri, "-m", model or "everywhere",
             "-o", "printer-error-policy=retry-job", "-E"],
            timeout=90,
        )  # fmt: skip
    except PrintError:
        # A driverless add that can't reach the printer fails but still leaves
        # a useless queue behind.
        try:
            _run_checked(["lpadmin", "-x", name])
        except PrintError:
            pass  # usually there was nothing to clean up
        raise


def remove_printer(name: str) -> None:
    _run_checked(["lpadmin", "-x", name])


def set_default_printer(name: str) -> None:
    """Make a printer the default for this Linux account. Deliberately not
    `lpadmin -d`: that needs extra rights, and an account's own default
    would override it anyway."""
    _run_checked(["lpoptions", "-d", name])


def resume_printer(name: str) -> None:
    _run_checked(["cupsenable", name])
