"""ASCII art banner shown on the login/bootstrap screens."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_BANNER = """\
 ###   ####   #   #   ####
#   #  #   #  ## ##  #
#####  ####   # # #   ###
#   #  #  #   #   #      #
#   #  #   #  #   #  ####

Arms Room Management System"""

DEFAULT_BANNER_PATH = Path.home() / ".config" / "arms" / "banner.txt"


def get_banner() -> str:
    """Unit-specific branding: if a custom banner file exists (default
    ~/.config/arms/banner.txt, overridable via ARMS_BANNER_PATH), its contents
    are shown verbatim instead of the default ARMS ASCII art."""
    banner_path = Path(os.environ.get("ARMS_BANNER_PATH", DEFAULT_BANNER_PATH))
    try:
        text = banner_path.read_text().rstrip("\n")
    except OSError:
        return DEFAULT_BANNER
    return text or DEFAULT_BANNER
