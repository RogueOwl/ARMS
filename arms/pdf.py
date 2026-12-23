"""Minimal PDF writer: just enough to lay out text, rules and boxes.

Stdlib-only on purpose, like auth.py - a printed report needs so little of the
format that it isn't worth adding a dependency to every ARMS package. Uses the
standard Helvetica, Times and Courier fonts every PDF viewer/printer already
has, so nothing is embedded. The tradeoff: only Windows-1252 characters (Western European) can be
drawn, see _encode().

Coordinates are PDF-native: points (1/72 inch), origin at the bottom left.
"""

from __future__ import annotations

import unicodedata

from arms import font_metrics

PAGE_WIDTH = 612  # US Letter
PAGE_HEIGHT = 792

# Font families, by the names text() takes: (PDF base font names for regular,
# bold, italic and bold italic).
FAMILIES = {
    "sans": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"),
    "serif": ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic"),
    "mono": ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique"),
}


def metrics(family: str = "sans", bold: bool = False, italic: bool = False):
    """(ascent, descent, line gap, widths) of a font, in 1/1000 of its size.
    widths are for Windows-1252 bytes 32-255."""
    if family == "mono":
        return 629, 157, 0, (600,) * 224
    return font_metrics.FONTS[(family, bold, italic)]


# Letters outside Windows-1252 that Unicode doesn't treat as letter + accent.
_PLAIN = str.maketrans("ŁłĐđ", "LlDd")


def _encode(text: str) -> bytes:
    """Encode for the PDF's WinAnsi fonts. A character outside that set loses
    its accent if it has one, and otherwise prints as '?'."""
    out = bytearray()
    for char in unicodedata.normalize("NFC", text).translate(_PLAIN):
        if unicodedata.category(char) == "Cc":
            char = " "
        try:
            out += char.encode("cp1252")
        except UnicodeEncodeError:
            out += unicodedata.normalize("NFKD", char)[0].encode("cp1252", "replace")
    return bytes(out)


def text_width(
    text: str, size: float, bold: bool = False, italic: bool = False, family: str = "sans",
) -> float:  # fmt: skip
    """Width of text, regular-weight Helvetica unless told otherwise."""
    widths = metrics(family, bold, italic)[3]
    total = 0
    for byte in _encode(text):
        width = widths[byte - 32] if byte >= 32 else 0
        total += width or widths[0]
    return total * size / 1000


def wrap(text: str, size: float, max_width: float, family: str = "sans") -> list[str]:
    """Split text into lines that fit, at spaces where possible and mid-word
    where not. Nothing is ever cut off. Always returns at least one line."""
    lines = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if text_width(candidate, size, family=family) <= max_width:
            line = candidate
            continue
        if line:
            lines.append(line)
        while text_width(word, size, family=family) > max_width and len(word) > 1:
            end = len(word) - 1
            while end > 1 and text_width(word[:end], size, family=family) > max_width:
                end -= 1
            lines.append(word[:end])
            word = word[end:]
        line = word
    lines.append(line)
    return lines


class PDF:
    def __init__(self, title: str, width: float = PAGE_WIDTH, height: float = PAGE_HEIGHT) -> None:
        self.title = title
        self.width = width
        self.height = height
        self._pages: list[bytearray] = []

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def add_page(self) -> None:
        self._pages.append(bytearray())

    def text(
        self, x: float, y: float, text: str, size: float, bold: bool = False,
        italic: bool = False, page: int = -1, scale: float = 100, family: str = "sans",
    ) -> None:  # fmt: skip
        """scale: horizontal scaling, in percent."""
        font = f"F{1 + bold + 2 * italic + 4 * list(FAMILIES).index(family)}"
        # Tz outlasts ET, so it's put back for the next text.
        squeeze = (b"%.1f Tz " % scale, b" 100 Tz") if scale != 100 else (b"", b"")
        self._pages[page] += b"BT /%s %.2f Tf %s%.2f %.2f Td %s Tj%s ET\n" % (
            font.encode(), size, squeeze[0], x, y, self._string(text), squeeze[1],
        )  # fmt: skip

    def line(
        self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5, cap: int = 0,
        gray: float = 0,
    ) -> None:  # fmt: skip
        """cap: 0 ends the line at its ends, 2 extends it by half its width (so
        that lines meeting at a corner join cleanly). gray: 0 black, 1 white."""
        self._pages[-1] += b"%s%.2f w %d J %.2f %.2f m %.2f %.2f l S%s\n" % (
            b"%.3f G " % gray if gray else b"", width, cap, x1, y1, x2, y2, b" 0 G" if gray else b"",
        )  # fmt: skip

    def rectangle(
        self, x: float, y: float, width: float, height: float, line_width: float = 0,
        fill: tuple[float, float, float] | None = None, radius: float = 0,
    ) -> None:  # fmt: skip
        """A box from (x, y), its bottom left, outlined if line_width is more
        than 0 and filled if fill (red, green, blue, each 0-1) is given. radius
        rounds its corners."""
        if not line_width and fill is None:
            return
        radius = max(0, min(radius, width / 2, height / 2))
        if radius:
            k = radius * 0.4477  # (1 - 0.5523), for a quarter circle drawn as a Bezier curve
            r, t = x + width, y + height
            path = (
                b"%.2f %.2f m %.2f %.2f l %.2f %.2f %.2f %.2f %.2f %.2f c "
                b"%.2f %.2f l %.2f %.2f %.2f %.2f %.2f %.2f c "
                b"%.2f %.2f l %.2f %.2f %.2f %.2f %.2f %.2f c "
                b"%.2f %.2f l %.2f %.2f %.2f %.2f %.2f %.2f c h"
            ) % (
                x + radius, y, r - radius, y, r - k, y, r, y + k, r, y + radius,
                r, t - radius, r, t - k, r - k, t, r - radius, t,
                x + radius, t, x + k, t, x, t - k, x, t - radius,
                x, y + radius, x, y + k, x + k, y, x + radius, y,
            )  # fmt: skip
        else:
            path = b"%.2f %.2f %.2f %.2f re" % (x, y, width, height)
        out = b"q "
        if fill is not None:
            out += b"%.3f %.3f %.3f rg " % fill
        if line_width:
            out += b"%.2f w " % line_width
        operator = b"B" if fill is not None and line_width else b"f" if fill is not None else b"S"
        self._pages[-1] += out + path + b" " + operator + b" Q\n"

    def shaded_box(self, x: float, y: float, width: float, height: float) -> None:
        self._pages[-1] += b"0.88 g %.2f %.2f %.2f %.2f re f 0 g\n" % (x, y, width, height)

    @staticmethod
    def _string(text: str) -> bytes:
        escaped = _encode(text).replace(b"\\", rb"\\").replace(b"(", rb"\(").replace(b")", rb"\)")
        return b"(" + escaped + b")"

    def to_bytes(self) -> bytes:
        # Objects 1-15 are fixed; each page then takes two (page, its content).
        page_ids = [16 + 2 * i for i in range(len(self._pages))]
        font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
        fonts = [name.encode() for names in FAMILIES.values() for name in names]
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Count %d /Kids [%s] >>"
            % (len(page_ids), b" ".join(b"%d 0 R" % i for i in page_ids)),
            b"<< /Producer (ARMS) /Title %s >>" % self._string(self.title),
        ] + [font % name for name in fonts]
        # Each page lists every font, F1 to F12, in FAMILIES order.
        resources = b" ".join(b"/F%d %d 0 R" % (i + 1, i + 4) for i in range(len(fonts)))
        for page_id, content in zip(page_ids, self._pages):
            objects.append(
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Contents %d 0 R "
                b"/Resources << /Font << %s >> >> >>"
                % (self.width, self.height, page_id + 1, resources)
            )
            objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
        for offset in offsets:
            out += b"%010d 00000 n \n" % offset
        out += b"trailer\n<< /Size %d /Root 1 0 R /Info 3 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objects) + 1, xref,
        )  # fmt: skip
        return bytes(out)
