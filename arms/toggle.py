"""An on/off switch that says which it is."""

from __future__ import annotations

from rich.text import Text

from textual.widgets import Switch


class TextSwitch(Switch):
    """Textual's Switch shows its state only by color, and can't be seen at all
    with the Linux console's 16 colors. Otherwise this works like a Switch."""

    DEFAULT_CSS = """
    TextSwitch:focus {
        text-style: reverse;
    }
    """

    def render(self) -> Text:
        return Text("[On ]" if self.value else "[Off]")

    def get_content_width(self, container, viewport) -> int:
        return 5
