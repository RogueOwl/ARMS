"""Buttons with a keyboard shortcut, shown by underlining its letter.

Mark the letter with "&" in the label: Button("&Save"), or "Sign &Out". Alt and
that letter then press the button from anywhere on its screen, even while
typing (see ArmsApp.on_event). Every button needs one, unique on its screen;
test_every_button_has_a_shortcut checks that.
"""

from __future__ import annotations

from textual import events
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Button as _Button


def _parse(label: str) -> tuple[Content, str]:
    """The label with its letter underlined, and that letter ("" without one)."""
    before, mark, after = label.partition("&")
    content = Content(before + after)
    if not mark or not after:
        return content, ""
    return content.stylize("underline", len(before), len(before) + 1), after[0].lower()


class Button(_Button):
    shortcut = ""

    def __init__(self, label: str, *args, **kwargs) -> None:
        content, self.shortcut = _parse(label)
        super().__init__(content, *args, **kwargs)

    def validate_label(self, label: str | Content) -> Content:
        # For labels changed later, whose letter may be another one.
        if isinstance(label, str):
            label, self.shortcut = _parse(label)
        return label

    def watch_label(self) -> None:
        self.refresh(layout=True)  # or it keeps its width and cuts a longer label off


def button_for_key(screen: Screen, event: events.Key) -> Button | None:
    """The button on this screen that the key is a shortcut for."""
    key = event.key.replace("shift+", "")
    # Without Alt on the Dashboard, as there's nowhere to type.
    if key.startswith("alt+"):
        key = key.removeprefix("alt+")
    elif not getattr(screen, "plain_shortcuts", False):
        return None
    if len(key) != 1:
        return None
    # The focus chain leaves out hidden and disabled ones.
    for widget in screen.focus_chain:
        if isinstance(widget, Button) and widget.shortcut == key.lower():
            return widget
    return None
