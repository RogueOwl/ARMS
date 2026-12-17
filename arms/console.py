"""Makes ARMS readable on the Linux console (a screen with no desktop).

A console font has 256 or 512 characters. Debian's have the line-drawing ones
but not the partial blocks Textual draws boxes and scrollbars with, so those
show up as garbage.
"""

from __future__ import annotations

import os


def is_linux_console() -> bool:
    return os.environ.get("TERM") == "linux"


def use_basic_characters() -> None:
    """Switch Textual to characters that console fonts have. Has to run before
    anything is drawn, and affects every Textual app in this process."""
    # Textual has no setting for this. If an update moves these, ARMS should
    # still start; test_console_characters notices.
    try:
        from textual import _border
        from textual.scrollbar import ScrollBarRender
        from textual.widgets import Header

        for name in ("inner", "outer", "thick", "block", "hkey", "vkey", "tall", "panel", "tab", "wide", "dashed"):
            _border.BORDER_CHARS[name] = _border.BORDER_CHARS["solid"]
            _border.BORDER_LOCATIONS[name] = _border.BORDER_LOCATIONS["solid"]
            _border.BORDER_LABEL_LOCATIONS[name] = _border.BORDER_LABEL_LOCATIONS["solid"]
        _border.BORDER_TITLE_FLIP.clear()
        # Spaces: the scrollbar then moves in whole rows.
        ScrollBarRender.VERTICAL_BARS = [" "] * 8
        ScrollBarRender.HORIZONTAL_BARS = [" "] * 8
        Header.icon._default = "*"
    except (ImportError, AttributeError, KeyError):
        pass
