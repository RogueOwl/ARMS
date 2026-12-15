"""Printing through CUPS, using its lpstat/lp command-line tools.

Both functions block on an external program, so call them from a thread.
"""

from __future__ import annotations

import os
import subprocess


class PrintError(Exception):
    """Printing failed; the message is fit to show to the user."""


def _run(args: list[str], timeout: float, stdin: bytes = b"") -> subprocess.CompletedProcess:
    # LC_ALL=C: lpstat's output is translated otherwise, and gets parsed below.
    env = {**os.environ, "LC_ALL": "C"}
    return subprocess.run(args, input=stdin, capture_output=True, timeout=timeout, env=env)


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


def print_pdf(data: bytes, printer: str, title: str) -> None:
    """Queue a PDF on a printer. Raises PrintError if CUPS won't take it."""
    try:
        result = _run(["lp", "-d", printer, "-t", title], timeout=30, stdin=data)
    except FileNotFoundError:
        raise PrintError("The 'lp' command was not found - install CUPS.") from None
    except subprocess.TimeoutExpired:
        raise PrintError("The print system did not respond.") from None
    except OSError as exc:
        raise PrintError(f"Could not run 'lp': {exc}") from None
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise PrintError(message or "The print system rejected the job.")
