"""ASCII art banner shown on the login/bootstrap screens."""

from __future__ import annotations

import os
from pathlib import Path

from arms import storage

DEFAULT_BANNER = """\
 ###   ####   #   #   ####
#   #  #   #  ## ##  #
#####  ####   # # #   ###
#   #  #  #   #   #      #
#   #  #   #  #   #  ####

Arms Room Management System"""

DEFAULT_BANNER_PATH = storage.DATA_DIR / "banner.txt"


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
