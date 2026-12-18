"""Minimal PDF writer: just enough to lay out text, rules and shaded boxes.

Stdlib-only on purpose, like auth.py - a printed report needs so little of the
format that it isn't worth adding a dependency to every ARMS package. Uses the
standard Helvetica fonts every PDF viewer/printer already has, so nothing is
embedded. The tradeoff: only Windows-1252 characters (Western European) can be
drawn, see _encode().

Coordinates are PDF-native: points (1/72 inch), origin at the bottom left.
"""

from __future__ import annotations

import unicodedata

PAGE_WIDTH = 612  # US Letter
PAGE_HEIGHT = 792

# Helvetica advance widths for ASCII 32-126, in 1/1000 of the font size
# (from Adobe's published font metrics).
_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)  # fmt: skip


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


def text_width(text: str, size: float) -> float:
    """Width of text in regular-weight Helvetica."""
    total = 0
    for char in _encode(text).decode("cp1252", "replace"):
        base = ord(unicodedata.normalize("NFKD", char)[0])  # accents don't change the width
        total += _WIDTHS[base - 32] if 32 <= base <= 126 else 1000
    return total * size / 1000


def wrap(text: str, size: float, max_width: float) -> list[str]:
    """Split text into lines that fit, at spaces where possible and mid-word
    where not. Nothing is ever cut off. Always returns at least one line."""
    lines = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if text_width(candidate, size) <= max_width:
            line = candidate
            continue
        if line:
            lines.append(line)
        while text_width(word, size) > max_width and len(word) > 1:
            end = len(word) - 1
            while end > 1 and text_width(word[:end], size) > max_width:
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
        italic: bool = False, page: int = -1, scale: float = 100,
    ) -> None:  # fmt: skip
        """scale: horizontal scaling, in percent."""
        font = f"F{1 + bold + 2 * italic}"
        # Tz outlasts ET, so it's put back for the next text.
        squeeze = (b"%.1f Tz " % scale, b" 100 Tz") if scale != 100 else (b"", b"")
        self._pages[page] += b"BT /%s %.2f Tf %s%.2f %.2f Td %s Tj%s ET\n" % (
            font.encode(), size, squeeze[0], x, y, self._string(text), squeeze[1],
        )  # fmt: skip

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5) -> None:
        self._pages[-1] += b"%.2f w %.2f %.2f m %.2f %.2f l S\n" % (width, x1, y1, x2, y2)

    def shaded_box(self, x: float, y: float, width: float, height: float) -> None:
        self._pages[-1] += b"0.88 g %.2f %.2f %.2f %.2f re f 0 g\n" % (x, y, width, height)

    @staticmethod
    def _string(text: str) -> bytes:
        escaped = _encode(text).replace(b"\\", rb"\\").replace(b"(", rb"\(").replace(b")", rb"\)")
        return b"(" + escaped + b")"

    def to_bytes(self) -> bytes:
        # Objects 1-7 are fixed; each page then takes two (page, its content).
        page_ids = [8 + 2 * i for i in range(len(self._pages))]
        font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Count %d /Kids [%s] >>"
            % (len(page_ids), b" ".join(b"%d 0 R" % i for i in page_ids)),
            font % b"Helvetica",
            font % b"Helvetica-Bold",
            font % b"Helvetica-Oblique",
            font % b"Helvetica-BoldOblique",
            b"<< /Producer (ARMS) /Title %s >>" % self._string(self.title),
        ]
        for page_id, content in zip(page_ids, self._pages):
            objects.append(
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                b"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R /F4 6 0 R >> >> >>"
                % (self.width, self.height, page_id + 1)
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
        out += b"trailer\n<< /Size %d /Root 1 0 R /Info 7 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objects) + 1, xref,
        )  # fmt: skip
        return bytes(out)
