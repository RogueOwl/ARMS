"""ASCII art banner shown on the login/bootstrap screens."""

from __future__ import annotations

import os
import re
import subprocess
import textwrap
from pathlib import Path

from rich.cells import cell_len

from arms import storage

DEFAULT_BANNER = """\
 ###   ####   #   #   ####
#   #  #   #  ## ##  #
#####  ####   # # #   ###
#   #  #  #   #   #      #
#   #  #   #  #   #  ####

Arms Room Management System"""

DEFAULT_BANNER_PATH = storage.DATA_DIR / "banner.txt"

DEFAULT_FONT = "standard"
# Fedora has no package with more fonts for figlet itself, but this one has some.
PYFIGLET_FONTS = "usr/lib/python3*/site-packages/pyfiglet/fonts"
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")


class FigletError(Exception):
    """The message is fit to show to the user."""


def get_banner_path() -> Path:
    return Path(os.environ.get("ARMS_BANNER_PATH", DEFAULT_BANNER_PATH))


def get_banner() -> str:
    """Unit-specific branding: if a custom banner file exists (default
    /opt/arms/banner.txt, overridable via ARMS_BANNER_PATH), its contents
    are shown verbatim instead of the default ARMS ASCII art."""
    try:
        text = get_banner_path().read_text().rstrip("\n")
    except OSError:
        return DEFAULT_BANNER
    return text or DEFAULT_BANNER


def get_custom_banner_text() -> str:
    """Raw custom banner file contents, or '' if none is set - used to
    pre-fill the Branding screen's editor (as opposed to get_banner(), which
    falls back to the default art and is for display, not editing)."""
    try:
        return get_banner_path().read_text()
    except OSError:
        return ""


def set_custom_banner(text: str) -> None:
    path = get_banner_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    path.write_text(text)
    if new:
        storage.share(path)


def clear_custom_banner() -> None:
    get_banner_path().unlink(missing_ok=True)


def max_size(columns: int, rows: int) -> tuple[int, int]:
    """The widest and highest banner that suits a terminal of this size."""
    # The login screen wraps wider lines, which ruins the art. 4 columns are for
    # its scrollbar and some margin, 17 rows for the form down to Log In.
    return max(columns - 4, 20), max(rows - 17, 1)


def describe_size(banner: str, columns: int, rows: int) -> str:
    """The banner's size, and the most that suits the terminal."""
    width, height = max_size(columns, rows)
    advice = f"Recommended for this terminal: up to {width} x {height}."
    lines = banner.rstrip("\n").split("\n")
    if lines == [""]:
        return advice
    return f"{max(map(cell_len, lines))} columns wide, {len(lines)} lines high.\n{advice}"


def figlet_fonts() -> dict[str, Path]:
    """The installed fonts, by name. Blocks, like draw_text()."""
    folder = Path(_figlet("-I2").strip())
    try:
        files = sorted(folder.iterdir())
    except OSError as exc:
        raise FigletError(f"Could not read figlet's fonts in {folder}: {exc.strerror}") from None
    for extra in sorted(Path("/").glob(PYFIGLET_FONTS)):
        files += sorted(extra.glob("*"))
    fonts: dict[str, Path] = {}
    for path in files:
        # .tlf is TOIlet's format, which figlet reads too.
        if path.suffix.lower() in (".flf", ".tlf"):
            fonts.setdefault(path.stem, path)  # figlet's own come first
    if not fonts:
        raise FigletError(f"figlet has no fonts in {folder}.")
    return dict(sorted(fonts.items(), key=lambda font: font[0].lower()))


def draw_text(text: str, font: Path, width: int) -> str:
    """The text in big letters. What doesn't fit the width goes on more lines,
    each centered. '' if the font has none of its characters."""
    # Through standard input, so that text starting with "-" isn't an option.
    art = _CONTROL.sub("", _figlet("-c", "-w", str(width), "-f", str(font), text=text))
    lines = [line.rstrip() for line in art.split("\n")]
    # The banner is centered as a whole, so only keep how lines differ.
    return textwrap.dedent("\n".join(lines)).strip("\n")


def _figlet(*args: str, text: str = "") -> str:
    try:
        result = subprocess.run(
            ["figlet", *args],
            input=text.encode("latin-1", "replace"),  # what figlet reads by default
            capture_output=True,
            timeout=10,
            start_new_session=True,  # nothing may write over the screen
        )
    except FileNotFoundError:
        raise FigletError("Big text needs the 'figlet' command: install the figlet package.") from None
    except subprocess.TimeoutExpired:
        raise FigletError("figlet took too long.") from None
    except OSError as exc:
        raise FigletError(f"Could not run figlet: {exc.strerror or exc}") from None
    if result.returncode != 0:
        reason = _CONTROL.sub("", result.stderr.decode("utf-8", "replace")).strip().split("\n")[0]
        raise FigletError(f"figlet failed: {reason or result.returncode}")
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return result.stdout.decode("latin-1")
