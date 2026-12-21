"""Makes ARMS look right where Textual's box characters don't.

A console font (the Linux text screen, with no desktop) has 256 or 512
characters. Debian's have the line-drawing ones but not the partial blocks
Textual draws boxes and scrollbars with, so those show up as garbage.

xterm, which dedicated systems with i3 use, has them all, but leaves slivers
of the wrong color next to them.
"""

from __future__ import annotations

import os
import re

# "round" is because the font built into Linux has no round corners.
_REPLACED_BORDERS = (
    "round", "inner", "outer", "thick", "block", "hkey", "vkey", "tall", "panel", "tab", "wide", "dashed",
)  # fmt: skip


def adapt_to_terminal() -> None:
    """Switch Textual to characters that suit this terminal. Has to run before
    anything is drawn, and affects every Textual app in this process."""
    _free_alt_keys()
    _keep_alt()
    # Textual has no setting for this. If an update moves these, ARMS should
    # still start; test_console_characters notices.
    try:
        if os.environ.get("TERM") == "linux":
            use_basic_characters()
        elif "XTERM_VERSION" in os.environ:  # only xterm itself sets this
            use_xterm_characters()
    except (ImportError, AttributeError, KeyError):
        pass


def _free_alt_keys() -> None:
    """Textual reads Alt and some keys as what a Mac means by them: Alt+B as
    Ctrl+Left, Alt+2 as a trademark sign. ARMS uses them for its buttons."""
    try:
        from textual._ansi_sequences import ANSI_SEQUENCES_KEYS
    except ImportError:
        return
    for key in "abcdefghijklmnopqrstuvwxyz0123456789":
        ANSI_SEQUENCES_KEYS.pop(f"\x1b{key}", None)


def _keep_alt() -> None:
    """Terminals with the kitty keyboard protocol may also say which text a key
    types, and Textual then ignores Alt. Konsole does that for Alt+B too, which
    ends up as just B. Leave the text out where it's only the key's own letter."""
    try:
        from textual._xterm_parser import XTermParser

        parse = XTermParser._parse_extended_key
    except (ImportError, AttributeError):
        return

    def parse_extended_key(self, sequence: str):
        match = re.fullmatch(r"\x1b\[(\d+);(\d+);(\d+)u", sequence)
        if match:
            key, modifiers, text = (int(number) for number in match.groups())
            # The modifiers are bits, plus 1. 2 is Alt.
            if (modifiers - 1) & 2 and chr(key).lower() == chr(text).lower():
                sequence = f"\x1b[{key};{modifiers}u"
        return parse(self, sequence)

    XTermParser._parse_extended_key = parse_extended_key


def use_basic_characters() -> None:
    from textual import _border
    from textual.scrollbar import ScrollBarRender

    for name in _REPLACED_BORDERS:
        _border.BORDER_CHARS[name] = _border.BORDER_CHARS["solid"]
        _border.BORDER_LOCATIONS[name] = _border.BORDER_LOCATIONS["solid"]
        _border.BORDER_LABEL_LOCATIONS[name] = _border.BORDER_LABEL_LOCATIONS["solid"]
    _border.BORDER_TITLE_FLIP.clear()
    # Spaces: the scrollbar then moves in whole rows.
    ScrollBarRender.VERTICAL_BARS = [" "] * 8
    ScrollBarRender.HORIZONTAL_BARS = [" "] * 8
    _replace_header_icon()


def use_xterm_characters() -> None:
    from textual import _border

    # Textual draws the left edge as a block in the background's color on top
    # of the edge's color, which then shows wherever the font's block is a
    # pixel short. Thin bars do without that.
    _border.BORDER_CHARS["tall"] = (("▕", "▔", "▏"), ("▕", " ", "▏"), ("▕", "▁", "▏"))
    _border.BORDER_LOCATIONS["tall"] = ((1, 0, 1),) * 3
    _replace_header_icon()


def _replace_header_icon() -> None:
    from textual.widgets import Header

    Header.icon._default = "*"
