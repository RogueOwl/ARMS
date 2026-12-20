"""Drawing XFA forms, the kind only Adobe Reader can open, as ordinary PDFs.

Many official Army forms are "dynamic XFA": the PDF holds no pages, only an
XML description of the form (the template) that Adobe Reader lays out itself,
so anything else, CUPS included, prints a page saying to install Adobe
Reader. This lays the template out instead and draws it with arms.pdf, so the
result prints anywhere.

It draws blank forms. It covers what the Army's forms use: positioned, flowed
(tb, lr-tb) and table layouts, page areas and breaks, text with rich-text
styles and hanging indents, lines, rectangles, borders, fills, captions,
check boxes, and page numbers. A form that uses anything else raises
XFAError, so that a form is never printed with parts missing. Scripts aren't
run, except that the usual page-number scripts are recognized. Fonts are
mapped to the standard PDF fonts: Times New Roman to Times, Courier to
Courier, anything else to Helvetica (the same widths as Arial).

Layout follows the XFA 3.3 specification, and was checked by overlaying the
result on pdf.js's rendering of the same forms (pdf.js lays out XFA too).
Coordinates are in points, from the top left, until they're handed to pdf.py.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace

from arms import pdf, pdf_read

LETTER = (612.0, 792.0)
_STOCKS = {"letter": LETTER, "legal": (612.0, 1008.0), "a4": (595.28, 841.89), "tabloid": (792.0, 1224.0), "ledger": (1224.0, 792.0)}  # fmt: skip
_UNITS = {"in": 72.0, "mm": 72 / 25.4, "cm": 72 / 2.54, "pt": 1.0, "mp": 0.001, "px": 0.75}
_CONTAINERS = {"subform", "area", "exclGroup"}
_CONTENT = {"draw", "field"} | _CONTAINERS
# Elements that may sit among a container's children without being drawn.
_IGNORED = {
    "assist", "bind", "bookend", "border", "break", "breakAfter", "breakBefore",
    "calculate", "connect", "desc", "event", "extras", "keep", "margin", "occur",
    "overflow", "pageSet", "para", "proto", "setProperty", "traversal", "validate",
    "variables", "medium", "contentArea", "pageArea",
}  # fmt: skip
_MAX_PAGES = 200
_MAX_INSTANCES = 200  # of one subform, rows added to fill a page included


class XFAError(Exception):
    """The form can't be drawn. The message is fit to show to the user."""


def render(data: bytes, title: str) -> bytes:
    """Draw the blank form in a PDF's XFA template. Raises XFAError (or
    pdf_read.PDFReadError) if it can't, or if the form was filled in, since
    a blank copy of that would leave out what someone typed."""
    template, datasets = pdf_read.xfa_packets(data)
    if template is None:
        raise XFAError("The PDF has no XFA form in it.")
    return render_template(template, title, datasets)


def render_template(template: bytes, title: str, datasets: bytes | None = None) -> bytes:
    try:
        root = ET.fromstring(template)
    except ET.ParseError as e:
        raise XFAError("The form's description is damaged.") from e
    form = _Form(root)
    if datasets and _filled_in(datasets, root):
        raise XFAError("This copy was filled in, and ARMS only draws blank forms.")
    # Twice: page numbers ("Page 1 of 2") need the page count, and the text
    # they're in is laid out with them.
    pages = form.paginate(page_count=1)
    form.fill(len(pages))
    pages = form.paginate(page_count=len(pages))
    width, height = pages[0].size
    out = pdf.PDF(title, width, height)
    for number, page in enumerate(pages, start=1):
        if page.size != (width, height):
            raise XFAError("The form has pages of different sizes.")
        out.add_page()
        painter = _Painter(out, height, number, len(pages), form)
        for laid, x, y in page.items:
            painter.paint(laid, x, y)
    return out.to_bytes()


def _filled_in(datasets: bytes, template: ET.Element) -> bool:
    """Whether a form's data holds anything typed in. Blank forms carry
    some values too: page numbers, and check boxes that are off."""
    try:
        root = ET.fromstring(datasets)
    except ET.ParseError:
        return True  # can't tell, so don't risk leaving anything out
    data = next((e for e in root.iter() if _tag(e) == "data"), None)
    if data is None:
        return False
    ignored: dict[str, set[str]] = {}  # name: values that are blank for it
    for element in template.iter():
        if _tag(element) != "field" or not element.get("name"):
            continue
        names = {element.get("name")}
        bind = _child(element, "bind")
        if bind is not None and bind.get("ref"):
            names.add(bind.get("ref").rsplit(".", 1)[-1].split("[")[0])
        ui = _ui(element)
        if _hidden(element) or _child(element, "calculate") is not None:
            blank = None  # anything: it's worked out, not typed
        elif ui is not None and _tag(ui) == "checkButton":
            items = [i.text or "" for i in _children(_child(element, "items"), "text")]
            blank = {items[1] if len(items) > 1 else "0", ""}
        else:
            continue
        for name in names:
            if blank is None or ignored.get(name, set()) is None:
                ignored[name] = None  # type: ignore[assignment]
            else:
                ignored.setdefault(name, set()).update(blank)
    for element in data.iter():
        if len(element) and not any(_tag(k) in ("body", "html", "p") for k in element):
            continue
        value = "".join(element.itertext()).strip()
        if not value:
            continue
        blank = ignored.get(_tag(element), set())
        if blank is None or value in blank:
            continue
        return True
    return False


# --- Values ---


def _tag(element: ET.Element) -> str:
    tag = element.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""  # "" for comments


def _measure(value: str | None, default: float = 0.0, unit: str = "in", em: float = 10.0) -> float:
    """A measurement in points ('12mm', '0.5in', '8pt'; plain numbers are in unit)."""
    if value is None or not value.strip():
        return default
    match = re.fullmatch(r"\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*([a-zA-Z%]*)\s*", value)
    if not match:
        return default
    number, given = float(match.group(1)), match.group(2).lower() or unit
    if given == "em":
        return number * em
    if given not in _UNITS:
        return default
    return number * _UNITS[given]


def _percent(value: str | None, default: float = 100.0) -> float:
    match = re.match(r"\s*([\d.]+)", value or "")
    return float(match.group(1)) if match else default


def _rgb(element: ET.Element | None, default=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    color = _child(element, "color") if element is not None else None
    if color is None:
        return default
    parts = re.findall(r"\d+", color.get("value", ""))
    if len(parts) != 3:
        return default
    return tuple(min(int(p), 255) / 255 for p in parts)  # type: ignore[return-value]


def _child(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    for kid in element:
        if _tag(kid) == name:
            return kid
    return None


def _children(element: ET.Element | None, name: str) -> list[ET.Element]:
    return [kid for kid in element if _tag(kid) == name] if element is not None else []


def _hidden(element: ET.Element | None) -> bool:
    return element is not None and element.get("presence", "visible") in ("hidden", "inactive")


def _visible(element: ET.Element | None) -> bool:
    """Drawn, not hidden or invisible."""
    return element is None or element.get("presence", "visible") == "visible"


def _printed(element: ET.Element) -> bool:
    relevant = element.get("relevant", "")
    return _visible(element) and not any(
        token.startswith("-") and token[1:] in ("print", "")
        for token in relevant.split()
    ) and not any(token in ("+screen", "screen") for token in relevant.split())  # fmt: skip


# --- Text ---


@dataclass(frozen=True)
class _Font:
    family: str = "mono"  # XFA's default typeface is Courier
    size: float = 10.0
    bold: bool = False
    italic: bool = False
    scale: float = 100.0
    underline: bool = False
    spacing: float = 0.0

    def width(self, text: str) -> float:
        width = pdf.text_width(text, self.size, self.bold, self.italic, self.family)
        return width * self.scale / 100 + self.spacing * len(text)

    @property
    def metrics(self):
        return pdf.metrics(self.family, self.bold, self.italic)


def _family(typeface: str) -> str:
    name = typeface.strip().strip("'\"").lower()
    if "courier" in name or name in ("monospace", "mono"):
        return "mono"
    if "times" in name or name in ("serif", "georgia", "minion pro", "garamond"):
        return "serif"
    return "sans"


def _font(element: ET.Element | None, base: _Font | None = None) -> _Font:
    """A <font> element over base (XFA's defaults if none)."""
    font = base or _Font()
    if element is None:
        return font
    if element.get("typeface"):
        font = replace(font, family=_family(element.get("typeface")))
    return replace(
        font,
        size=_measure(element.get("size"), font.size, "pt"),
        bold=element.get("weight", "bold" if font.bold else "normal") == "bold",
        italic=element.get("posture", "italic" if font.italic else "normal") == "italic",
        scale=_percent(element.get("fontHorizontalScale"), font.scale),
        underline=element.get("underline", "1" if font.underline else "0") != "0",
        spacing=_measure(element.get("letterSpacing"), font.spacing, "pt", font.size),
    )


# From the top of a line to its baseline, in em: measured for Arial; Times is
# taken to differ by its descent, the difference between the fonts.
_BASELINE = {"sans": 0.7895, "serif": 0.7855, "mono": 0.7895}


@dataclass(frozen=True)
class _Para:
    h_align: str = "left"
    v_align: str = "top"
    line_height: float = 0.0  # 0: from the font
    margin_left: float = 0.0
    margin_right: float = 0.0
    space_above: float = 0.0
    space_below: float = 0.0
    indent: float = 0.0


def _para(element: ET.Element | None, base: _Para | None = None) -> _Para:
    para = base or _Para()
    if element is None:
        return para
    return _Para(
        h_align=element.get("hAlign", para.h_align),
        v_align=element.get("vAlign", para.v_align),
        line_height=_measure(element.get("lineHeight"), para.line_height, "pt"),
        margin_left=_measure(element.get("marginLeft"), para.margin_left, "pt"),
        margin_right=_measure(element.get("marginRight"), para.margin_right, "pt"),
        space_above=_measure(element.get("spaceAbove"), para.space_above, "pt"),
        space_below=_measure(element.get("spaceBelow"), para.space_below, "pt"),
        indent=_measure(element.get("textIndent"), para.indent, "pt"),
    )


@dataclass
class _Paragraph:
    para: _Para
    # (text, font, kept): kept spaces don't collapse; "\n" alone is a line break.
    pieces: list[tuple[str, _Font, bool]] = field(default_factory=list)


@dataclass
class _Line:
    segments: list[tuple[str, _Font]]
    width: float
    height: float
    ascent: float
    indent: float  # from the left margin
    para: _Para
    space_above: float = 0.0  # before this line, when it starts a paragraph
    space_below: float = 0.0
    gap: float = 0.0  # of height, below the text: not counted after the last line


@dataclass
class _Text:
    lines: list[_Line]

    @property
    def height(self) -> float:
        total = sum(line.space_above + line.height + line.space_below for line in self.lines)
        return total - (self.lines[-1].gap if self.lines else 0)

    @property
    def width(self) -> float:
        return max((line.indent + line.width + line.para.margin_left + line.para.margin_right for line in self.lines), default=0)  # fmt: skip


def _css(style: str) -> dict[str, str]:
    out = {}
    for part in style.split(";"):
        name, _, value = part.partition(":")
        if value.strip():
            out[name.strip().lower()] = value.strip()
    return out


def _css_font(styles: dict[str, str], font: _Font) -> _Font:
    if "font-family" in styles:
        font = replace(font, family=_family(styles["font-family"].split(",")[0]))
    if "font-size" in styles:
        font = replace(font, size=_measure(styles["font-size"], font.size, "pt", font.size))
    weight = styles.get("font-weight")
    if weight:
        font = replace(font, bold=weight == "bold" or (weight.isdigit() and int(weight) >= 600))
    if "font-style" in styles:
        font = replace(font, italic=styles["font-style"] in ("italic", "oblique"))
    if "text-decoration" in styles:
        font = replace(font, underline="underline" in styles["text-decoration"])
    if "letter-spacing" in styles:
        font = replace(font, spacing=_measure(styles["letter-spacing"], 0, "pt", font.size))
    if "xfa-font-horizontal-scale" in styles:
        font = replace(font, scale=_percent(styles["xfa-font-horizontal-scale"]))
    return font


def _css_para(styles: dict[str, str], para: _Para, size: float) -> _Para:
    names = {
        "text-indent": "indent", "margin-left": "margin_left", "margin-right": "margin_right",
        "margin-top": "space_above", "margin-bottom": "space_below", "line-height": "line_height",
    }  # fmt: skip
    for css, name in names.items():
        if css in styles:
            para = replace(para, **{name: _measure(styles[css], getattr(para, name), "pt", size)})
    if "text-align" in styles:
        para = replace(para, h_align=styles["text-align"])
    if "vertical-align" in styles and styles["vertical-align"] in ("top", "middle", "bottom"):
        para = replace(para, v_align=styles["vertical-align"])
    return para


def _rich_text(body: ET.Element, font: _Font, para: _Para, embed) -> list[_Paragraph]:
    """XHTML (exData) into paragraphs. embed(id) gives a floating field's value."""
    paragraphs: list[_Paragraph] = []
    current: list[_Paragraph] = []

    def ensure(p: _Para) -> _Paragraph:
        if not current:
            current.append(_Paragraph(p))
            paragraphs.append(current[0])
        return current[0]

    def walk(element: ET.Element, font: _Font, para: _Para, kept: bool) -> None:
        name = _tag(element)
        styles = _css(element.get("style", ""))
        font = _css_font(styles, font)
        para = _css_para(styles, para, font.size)
        spacerun = styles.get("xfa-spacerun") == "yes"
        kept = kept or spacerun
        block = name in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6")
        if name in ("b", "strong"):
            font = replace(font, bold=True)
        elif name in ("i", "em"):
            font = replace(font, italic=True)
        elif name == "u":
            font = replace(font, underline=True)
        elif name not in ("body", "html", "span", "p", "div", "br", "sup", "sub", "a", "li", "ol", "ul") and not block:
            raise XFAError(f"The form uses <{name}> in its text, which ARMS can't draw.")
        if block:
            current.clear()
            ensure(para)
        if name == "br":
            ensure(para).pieces.append(("\n", font, True))
        embedded = next((v for k, v in element.attrib.items() if k.endswith("}embed") or k == "embed"), None)
        if embedded:
            ensure(para).pieces.append((embed(embedded), font, True))
        if element.text:
            # A space run's spaces, often no-break spaces, still break lines.
            text = element.text.replace("\xa0", " ") if spacerun else element.text
            ensure(para).pieces.append((text, font, kept))
        for kid in element:
            walk(kid, font, para, kept)
            if kid.tail:
                ensure(para).pieces.append((kid.tail, font, kept and not spacerun))
        if block:
            current.clear()

    walk(body, font, para, False)
    return paragraphs


def _plain_text(text: str, font: _Font, para: _Para) -> list[_Paragraph]:
    lines = re.split(r"\r\n|[\n\r\u2028\u2029]", text)
    return [_Paragraph(para, [(line, font, True)]) for line in lines]


def _value_text(value: ET.Element | None, font: _Font, para: _Para, embed) -> list[_Paragraph] | None:
    """The text in a <value>, or None if it holds none."""
    if value is None or len(value) == 0:
        return None
    content = value[0]
    kind = _tag(content)
    if kind == "exData":
        if content.get("contentType", "") not in ("text/html", "text/xml"):
            if (content.text or "").strip() or len(content):
                raise XFAError("The form has pictures or other content ARMS can't draw.")
            return None
        body = next((e for e in content.iter() if _tag(e) == "body"), None)
        if body is None:
            return _plain_text("".join(content.itertext()), font, para) if (content.text or "").strip() else None
        return _rich_text(body, font, para, embed)
    if kind in ("text", "integer", "decimal", "float", "date", "time", "dateTime", "boolean"):
        text = content.text or ""
        return _plain_text(text, font, para) if text else None
    if kind == "image":
        if (content.text or "").strip() or content.get("href"):
            raise XFAError("The form has pictures, which ARMS can't draw.")
        return None
    return None


def _tokens(paragraph: _Paragraph) -> list[tuple[str, _Font] | None]:
    """Words and spaces, with whitespace collapsed as in HTML except where
    kept. None is a line break."""
    out: list[tuple[str, _Font] | None] = []
    last_space = True  # at the start, leading spaces go
    for text, font, kept in paragraph.pieces:
        if text == "\n" and kept:
            out.append(None)
            last_space = True
            continue
        if kept:
            for part in re.split(r"( +)", text.replace("\t", " ")):
                if part:
                    out.append((part, font))
            last_space = text.endswith(" ")
            continue
        for part in re.split(r"(\s+)", text):
            if not part:
                continue
            if part.isspace():
                if not last_space:
                    out.append((" ", font))
                    last_space = True
            else:
                out.append((part, font))
                last_space = False
    return out


def _layout_text(paragraphs: list[_Paragraph], width: float | None) -> _Text:
    """Wrap paragraphs to width (None: never wrap)."""
    lines: list[_Line] = []
    for paragraph in paragraphs:
        para = paragraph.para
        start = len(lines)
        words: list[list[tuple[str, _Font]]] = []  # each word or run of spaces, as segments; [] a break
        for token in _tokens(paragraph):
            if token is None:
                words.append([])
            elif words and words[-1] and words[-1][-1][0].startswith(" ") == token[0].startswith(" "):
                words[-1].append(token)
            else:
                words.append([token])
        current: list[tuple[str, _Font]] = []

        def finish() -> None:
            while current and current[-1][0].isspace():  # where it wrapped
                current.pop()
            used = [f for _, f in current] or [paragraph.pieces[0][1] if paragraph.pieces else _Font()]
            size = max(f.size for f in used)
            # Measured from the baselines Designer caches in templates: lines
            # are 1.2 em apart unless the paragraph says otherwise, the last
            # one ends 1 em below its top, and the baseline is a fixed
            # distance below the top whatever the spacing.
            lines.append(_Line(
                _merge(current), sum(f.width(t) for t, f in current), para.line_height or 1.2 * size,
                max(f.size * _BASELINE[f.family] for f in used), _indent(para, len(lines) == start),
                para, gap=0.0 if para.line_height else 0.2 * size,
            ))  # fmt: skip
            current.clear()

        broke = False  # the last thing was a line break
        for word in words:
            broke = not word
            if not word:
                finish()
                continue
            if width is not None and current and not word[0][0].startswith(" "):
                room = width - para.margin_left - para.margin_right - _indent(para, len(lines) == start)
                used = sum(f.width(t) for t, f in current)
                # Adobe measures a line to its last letter's ink, not its full
                # advance, so a line may overrun by that letter's right
                # bearing (checked against the line breaks Designer caches).
                slack = 0.04 * word[-1][1].size
                if any(not t.isspace() for t, _ in current) and used + sum(f.width(t) for t, f in word) > room + slack:
                    finish()
            current.extend(word)
        if not broke or len(lines) == start:  # as in HTML, <p>a<br/></p> is one line
            finish()
        lines[start].space_above = para.space_above
        lines[-1].space_below = para.space_below
    return _Text(lines)


def _indent(para: _Para, first: bool) -> float:
    """From the left margin: a positive indent moves the first line, a
    negative (hanging) one all the others."""
    if first:
        return max(para.indent, 0.0)
    return max(-para.indent, 0.0)


def _merge(segments: list[tuple[str, _Font]]) -> list[tuple[str, _Font]]:
    out: list[tuple[str, _Font]] = []
    for text, font in segments:
        if out and out[-1][1] == font:
            out[-1] = (out[-1][0] + text, font)
        else:
            out.append((text, font))
    return out


# --- The form ---


@dataclass
class _Laid:
    """An element laid out: its size, and its children's positions inside it."""

    element: ET.Element
    width: float
    height: float
    children: list[tuple[float, float, _Laid]] = field(default_factory=list)


@dataclass
class _Page:
    area: ET.Element
    size: tuple[float, float]
    content: tuple[float, float, float, float]  # x, y, width, height
    items: list[tuple[_Laid, float, float]] = field(default_factory=list)
    used: float = 0.0  # of the content area's height
    filled: bool = False  # anything flowed onto it yet


class _Form:
    def __init__(self, root: ET.Element) -> None:
        self.root = root
        if _tag(root) != "template":
            raise XFAError("The form's description is damaged.")
        self.ids = {e.get("id"): e for e in root.iter() if e.get("id")}
        self.names: dict[str, list[ET.Element]] = {}
        for element in root.iter():
            if element.get("name"):
                self.names.setdefault(element.get("name"), []).append(element)
        self._check(root)
        top = next((e for e in root if _tag(e) == "subform"), None)
        if top is None:
            raise XFAError("The form has nothing in it.")
        self.top = top
        page_set = _child(top, "pageSet")
        self.areas = [e for e in (page_set if page_set is not None else []) if _tag(e) == "pageArea"]
        if not self.areas or any(_child(a, "contentArea") is None for a in self.areas):
            raise XFAError("The form has no pages to draw on.")
        self.page_number = 1
        self.page_count = 1
        # Instances added to repeating subforms beyond their initial count, by id.
        self.extra: dict[int, int] = {}
        # Tables whose screen-only columns were given away (widths, by id),
        # and the column headings above them that moved: (x, w), or None
        # for one that went with the columns.
        self.widths: dict[int, list[float]] = {}
        self.moved: dict[int, tuple[float, float | None] | None] = {}
        self._drop_screen_columns()

    def _check(self, root: ET.Element) -> None:
        for element in root.iter():
            name = _tag(element)
            if name in ("subformSet", "arc", "barcode", "imageEdit"):
                if name == "imageEdit" and (element.get("data") is None):
                    continue  # an empty picture box is just a box
                raise XFAError(f"The form uses <{name}>, which ARMS can't draw yet.")
            if element.get("rotate") not in (None, "0", "360"):
                raise XFAError("The form has rotated text, which ARMS can't draw yet.")
            if element.get("use") or element.get("usehref"):
                if name not in ("manifest",):
                    raise XFAError("The form uses prototypes, which ARMS can't draw yet.")
            if name == "subform" and element.get("layout") in ("rl-tb", "rl-row"):
                raise XFAError("The form flows right to left, which ARMS can't draw.")

    # --- Columns only for the screen ---

    def _drop_screen_columns(self) -> None:
        """Give the columns of a table that only hold buttons for the screen
        (the 3161's add and move row buttons, relevant="-print") to its
        widest column, by request, instead of printing them empty. The
        headings drawn above the table move with its columns."""
        parents = {kid: parent for parent in self.root.iter() for kid in parent}
        for table in self.root.iter():
            if _tag(table) != "subform" or table.get("layout") != "table":
                continue
            try:
                widths = [_measure(c) for c in (table.get("columnWidths") or "").split()]
            except ValueError:
                continue
            if not widths or "-1" in (table.get("columnWidths") or "").split():
                continue
            unused: set[int] = set()
            printed: list[range] = []
            for row in table:
                if _tag(row) != "subform" or row.get("layout") != "row":
                    continue
                column = 0
                for cell in row:
                    if _tag(cell) not in _CONTENT or _hidden(cell):
                        continue
                    span = int(cell.get("colSpan") or 1)
                    span = len(widths) - column if span < 0 else span
                    columns = range(column, min(column + span, len(widths)))
                    if _printed(cell):
                        printed.append(columns)
                    else:
                        unused.update(columns)
                    column += span
            # A printed cell that lies wholly in them keeps its columns.
            for columns in printed:
                if columns and all(c in unused for c in columns):
                    unused.difference_update(columns)
            kept = [c for c in range(len(widths)) if c not in unused]
            if not unused or not kept:
                continue
            widest = max(kept, key=lambda c: widths[c])
            new = [0.0 if c in unused else w for c, w in enumerate(widths)]
            new[widest] += sum(widths[c] for c in unused)
            self.widths[id(table)] = new
            parent = parents.get(table)
            if parent is not None:
                self._move_headings(parent, table, widths, new)

    def _move_headings(self, parent, table, old: list[float], new: list[float]) -> None:
        """Move the column headings in the positioned subform just before the
        table: what's below its last line across the whole width."""
        siblings = [kid for kid in parent if _tag(kid) in _CONTENT and not _hidden(kid)]
        index = siblings.index(table) if table in siblings else 0
        header = siblings[index - 1] if index > 0 else None
        if header is None or _tag(header) != "subform" or header.get("layout", "position") != "position":
            return
        width = _measure(header.get("w"))
        band = None
        for kid in header:
            value = _child(kid, "value")
            if _tag(kid) == "draw" and value is not None and _child(value, "line") is not None:
                if not _measure(kid.get("h")) and _measure(kid.get("w")) >= 0.95 * width > 0:
                    band = max(band or 0.0, _measure(kid.get("y")))
        if band is None:
            return
        origin = _measure(table.get("x")) - _measure(header.get("x")) - _insets(_child(header, "margin"))[0]
        edges = [0.0]
        for w in old:
            edges.append(edges[-1] + w)
        starts = [0.0]
        for w in new:
            starts.append(starts[-1] + w)

        def place(x: float) -> tuple[float, bool]:
            """Where x goes, and whether it was in a column that went."""
            t = x - origin
            for c, w in enumerate(old):
                if edges[c] <= t < edges[c + 1]:
                    if not new[c]:
                        return origin + starts[c], True
                    return origin + starts[c] + (t - edges[c]) * new[c] / w, False
            return x, False

        for kid in header:
            if _tag(kid) not in _CONTENT or _measure(kid.get("y")) < band - 0.01:
                continue
            x = _measure(kid.get("x"))
            w = _measure(kid.get("w")) if kid.get("w") else None
            left, gone = place(x)
            if w is None or kid.get("anchorType", "topLeft") != "topLeft":
                self.moved[id(kid)] = None if gone and not w else (left, w)
                continue
            right, right_gone = place(x + w - 0.01)
            value = _child(kid, "value")
            shape = value is not None and any(_tag(v) in ("line", "rectangle") for v in value)
            if gone and right_gone:
                self.moved[id(kid)] = None
            elif shape or not w:
                self.moved[id(kid)] = (left, max(0.0, right + 0.01 - left) if w else 0.0)
            else:
                # Text keeps its width, so it wraps as before, centred where
                # its centre went.
                centre, _ = place(x + w / 2)
                self.moved[id(kid)] = (centre - w / 2, w)

    # --- Pages ---

    def paginate(self, page_count: int) -> list[_Page]:
        self.page_count = page_count
        self.pages: list[_Page] = []
        self.area_use = {id(a): 0 for a in self.areas}
        self._flow(self.top, 0.0, None)
        if not self.pages:
            self._new_page(self.areas[0])
        return self.pages

    def fill(self, page_count: int) -> None:
        """Repeat each subform that can repeat (the rows a form has buttons
        to add) as often as fits, since a blank copy is filled in by hand.
        Never adds a page or pushes anything off one."""

        def fits() -> bool:
            pages = self.paginate(page_count)
            return len(pages) <= len(before) and all(
                p.used <= max(b.used, b.content[3]) + 0.01 for p, b in zip(pages, before)
            )

        for element in self.root.iter():
            if _tag(element) != "subform" or not _repeats(element):
                continue
            before = self.paginate(page_count)
            key = id(element)
            # Double until it doesn't fit, then halve the gap: one row too
            # many is usually found at once, without laying out 100 pages.
            low, high, most = 0, 1, _room(element, 0)  # low always fits
            while high <= most:
                self.extra[key] = high
                if not fits():
                    break
                low, high = high, high * 2
            high = min(high - 1, most)
            while low < high:
                middle = (low + high + 1) // 2
                self.extra[key] = middle
                if fits():
                    low = middle
                else:
                    high = middle - 1
            self.extra[key] = low

    def _new_page(self, area: ET.Element | None = None, content_name: str | None = None) -> _Page:
        if len(self.pages) >= _MAX_PAGES:
            raise XFAError("The form is too long.")
        if area is None:
            area = self._next_area()
        self.area_use[id(area)] += 1
        medium = _child(area, "medium")
        width, height = _STOCKS.get((medium.get("stock") if medium is not None else "letter") or "letter", LETTER)
        if medium is not None:
            short = _measure(medium.get("short"), min(width, height))
            long_ = _measure(medium.get("long"), max(width, height))
            width, height = (long_, short) if medium.get("orientation") == "landscape" else (short, long_)
        areas = _children(area, "contentArea")
        content = next((c for c in areas if content_name and c.get("name") == content_name), areas[0])
        page = _Page(
            area, (round(width, 2), round(height, 2)),
            (_measure(content.get("x")), _measure(content.get("y")), _measure(content.get("w")), _measure(content.get("h"))),
        )  # fmt: skip
        self.pages.append(page)
        self.page_number = len(self.pages)
        for kid in area:
            if _tag(kid) in _CONTENT and not _hidden(kid):
                laid = self.lay(kid)
                page.items.append((laid, _measure(kid.get("x")), _measure(kid.get("y"))))
        return page

    def _next_area(self) -> ET.Element:
        """The page area for a page with no break to say: the current one
        while it may be used again, else the next."""
        current = self.pages[-1].area if self.pages else None
        order = self.areas if current is None else self.areas[self.areas.index(current) :] + self.areas
        for area in order:
            occur = _child(area, "occur")
            most = int((occur.get("max") if occur is not None else None) or -1)
            if most < 0 or self.area_use[id(area)] < most:
                return area
        return self.areas[-1]

    def _break(self, element: ET.Element) -> None:
        """Start a new page if element breaks before itself."""
        before = _child(element, "breakBefore")
        if before is None or before.get("targetType", "auto") not in ("pageArea", "contentArea"):
            return
        area, content_name = self._target(before.get("target", ""))
        page = self.pages[-1] if self.pages else None
        if page is not None and not page.filled and (area is None or page.area is area):
            return
        self._new_page(area, content_name)

    def _target(self, target: str) -> tuple[ET.Element | None, str | None]:
        target = target.strip()
        if not target:
            return None, None
        if target.startswith("#"):
            element = self.ids.get(target[1:])
        else:
            parts = [p.split("[")[0] for p in target.split(".")]
            element = next((a for a in self.areas if a.get("name") == parts[0]), None)
            if element is None:
                kinds = ("pageArea", "contentArea")
                element = next((e for e in self.names.get(parts[-1], []) if _tag(e) in kinds), None)
            if element is not None and _tag(element) == "pageArea" and len(parts) > 1:
                return element, parts[-1]
        if element is None:
            return None, None
        if _tag(element) == "contentArea":
            parent = next((a for a in self.areas if element in list(a)), None)
            return parent, element.get("name")
        return (element, None) if _tag(element) == "pageArea" else (None, None)

    def _place(self, laid: _Laid, x: float) -> None:
        if not self.pages:
            self._new_page(self.areas[0])
        page = self.pages[-1]
        if page.used + laid.height > page.content[3] + 0.01 and page.filled:
            page = self._new_page()
        page.items.append((laid, page.content[0] + x, page.content[1] + page.used))
        page.used += laid.height
        page.filled = True

    def _flow(self, container: ET.Element, x: float, width: float | None) -> None:
        """Flow a tb or lr-tb container's children onto pages."""
        if width is None:
            width = _measure(container.get("w")) or None
        layout = container.get("layout", "position")
        margin = _insets(_child(container, "margin"))
        x += margin[0]
        inner = None if width is None else width - margin[0] - margin[2]
        row: list[_Laid] = []
        for kid in self._instances(container):
            if _tag(kid) == "subform":
                self._break(kid)
            if not self.pages:
                self._new_page(self.areas[0])
            if inner is None:
                inner = self.pages[-1].content[2] - margin[0] - margin[2]
            kid_layout = kid.get("layout", "position")
            if (
                _tag(kid) == "subform" and kid_layout in ("tb", "lr-tb", "table")
                and kid.get("h") is None and layout != "lr-tb" and _child(kid, "border") is None
            ):  # fmt: skip
                # Flowed containers split across pages, so their children
                # are placed one at a time.
                kid_width = _measure(kid.get("w")) if kid.get("w") else inner
                if kid_layout == "table":
                    self._flow_table(kid, x, kid_width)
                else:
                    self._flow(kid, x, kid_width)
                continue
            laid = self.lay(kid, inner)
            if layout == "lr-tb":
                if row and sum(r.width for r in row) + laid.width > inner + 0.01:
                    self._place_row(row, x)
                    row = []
                row.append(laid)
            else:
                self._place(laid, x)
        if row:
            self._place_row(row, x)

    def _place_row(self, row: list[_Laid], x: float) -> None:
        line = _Laid(row[0].element, sum(r.width for r in row), max(r.height for r in row))
        line.element = ET.Element("subform")  # a plain holder for the row
        offset = 0.0
        for laid in row:
            line.children.append((offset, 0.0, laid))
            offset += laid.width
        self._place(line, x)

    def _flow_table(self, table: ET.Element, x: float, width: float) -> None:
        columns = self._columns(table, width)
        for kid in self._instances(table):
            if _tag(kid) == "subform":
                self._break(kid)
            if not self.pages:
                self._new_page(self.areas[0])
            if _tag(kid) == "subform" and kid.get("layout") == "row":
                self._place(self._lay_row(kid, columns), x)
            else:
                self._place(self.lay(kid, sum(columns)), x)

    def _instances(self, container: ET.Element):
        """The container's children to lay out, each repeated as many times
        as it occurs to begin with."""
        for kid in container:
            name = _tag(kid)
            if name in _IGNORED or not name:
                continue
            if name not in _CONTENT:
                raise XFAError(f"The form uses <{name}>, which ARMS can't draw yet.")
            if _hidden(kid):
                continue
            for _ in range(_occurrences(kid) + self.extra.get(id(kid), 0)):
                yield kid

    # --- Sizes ---

    def lay(
        self, element: ET.Element, available: float | None = None,
        size: tuple[float | None, float | None] = (None, None),
    ) -> _Laid:  # fmt: skip
        """Lay out an element. available: the width a flowed container fills
        if it has none of its own. size: the width and height a table cell
        is given, either None to work it out."""
        if _tag(element) in _CONTAINERS:
            return self._lay_container(element, available, size)
        w = size[0] if size[0] is not None else _measure(element.get("w")) if element.get("w") else None
        h = size[1] if size[1] is not None else _measure(element.get("h")) if element.get("h") else None
        if w is None:
            w = _clamp(self._natural(element, None)[0], element, "W")
        if h is None:
            h = _clamp(self._natural(element, w)[1], element, "H")
        return _Laid(element, w, h)

    def _natural(self, element: ET.Element, width: float | None) -> tuple[float, float]:
        """The size an element's content needs (for minW/minH elements)."""
        margin = _insets(_child(element, "margin"))
        extra_w, extra_h = margin[0] + margin[2], margin[1] + margin[3]
        value = _child(element, "value")
        content = value[0] if value is not None and len(value) else None
        if content is not None and _tag(content) in ("line", "rectangle", "arc"):
            return 0.0, 0.0
        inner = None if width is None else max(0.0, width - extra_w)
        if _tag(element) == "field":
            caption = _child(element, "caption")
            place, reserve = self._caption_size(element, inner)
            if caption is not None and place in ("left", "right") and inner is not None:
                inner = max(0.0, inner - reserve)
            text = self.text(element, inner)
            text_w, text_h = (text.width, text.height) if text else (0.0, 0.0)
            ui = _ui(element)
            if ui is not None and _tag(ui) == "checkButton":
                size = _measure(ui.get("size"), 10.0)
                text_w, text_h = max(text_w, size), max(text_h, size)
            if caption is not None and reserve:
                if place in ("left", "right"):
                    caption_text = self.caption_text(element, reserve)
                    caption_h = caption_text.height if caption_text else 0.0
                    return text_w + reserve + extra_w, max(text_h, caption_h) + extra_h
                return max(text_w, reserve) + extra_w, text_h + reserve + extra_h
            return text_w + extra_w, text_h + extra_h
        text = self.text(element, inner)
        if text is None:
            return extra_w, extra_h
        return text.width + extra_w, text.height + extra_h

    def _caption_size(self, element: ET.Element, inner: float | None) -> tuple[str, float]:
        caption = _child(element, "caption")
        if caption is None or not _visible(caption):
            return "left", 0.0
        place = caption.get("placement", "left")
        if caption.get("reserve") and _measure(caption.get("reserve")) > 0:
            return place, _measure(caption.get("reserve"))
        text = self.caption_text(element, None if place in ("left", "right", "inline") else inner)
        if text is None:
            return place, 0.0
        margin = _insets(_child(caption, "margin"))
        if place in ("left", "right", "inline"):
            return place, text.width + margin[0] + margin[2]
        return place, text.height + margin[1] + margin[3]

    def _lay_container(self, element: ET.Element, available: float | None, size) -> _Laid:
        layout = element.get("layout", "position")
        margin = _insets(_child(element, "margin"))
        w = size[0] if size[0] is not None else _measure(element.get("w")) if element.get("w") else None
        h = size[1] if size[1] is not None else _measure(element.get("h")) if element.get("h") else None
        if w is None and layout != "position":
            w = available
        laid = _Laid(element, w or 0.0, h or 0.0)
        inner = None if w is None else w - margin[0] - margin[2]
        if layout == "position":
            right = bottom = 0.0
            for kid in self._instances(element):
                kx, ky = _measure(kid.get("x")), _measure(kid.get("y"))
                if id(kid) in self.moved:
                    if self.moved[id(kid)] is None:
                        continue
                    kx, kw = self.moved[id(kid)]
                    kid_laid = self.lay(kid, size=(kw, None))
                else:
                    kid_laid = self.lay(kid)
                kx, ky = _anchor(kid, kx, ky, kid_laid)
                laid.children.append((margin[0] + kx, margin[1] + ky, kid_laid))
                right, bottom = max(right, kx + kid_laid.width), max(bottom, ky + kid_laid.height)
            natural_w, natural_h = right + margin[0] + margin[2], bottom + margin[1] + margin[3]
        elif layout == "table":
            columns = self._columns(element, inner or 0.0)
            y = 0.0
            for kid in self._instances(element):
                if _tag(kid) == "subform" and kid.get("layout") == "row":
                    kid_laid = self._lay_row(kid, columns)
                else:
                    kid_laid = self.lay(kid, sum(columns))
                laid.children.append((margin[0], margin[1] + y, kid_laid))
                y += kid_laid.height
            natural_w, natural_h = sum(columns) + margin[0] + margin[2], y + margin[1] + margin[3]
        elif layout in ("tb", "lr-tb", "row"):
            if inner is None:
                inner = 0.0
            x = y = line_h = widest = 0.0
            for kid in self._instances(element):
                kid_laid = self.lay(kid, inner if layout == "tb" else None)
                if layout == "lr-tb" and x > 0 and x + kid_laid.width > inner + 0.01:
                    y += line_h
                    x = line_h = 0.0
                if layout == "tb":
                    laid.children.append((margin[0], margin[1] + y, kid_laid))
                    y += kid_laid.height
                    widest = max(widest, kid_laid.width)
                else:
                    laid.children.append((margin[0] + x, margin[1] + y, kid_laid))
                    x += kid_laid.width
                    line_h = max(line_h, kid_laid.height)
                    widest = max(widest, x)
            y += line_h
            natural_w, natural_h = widest + margin[0] + margin[2], y + margin[1] + margin[3]
        else:
            raise XFAError(f"The form uses a '{layout}' layout, which ARMS can't draw.")
        laid.width = w if w is not None else _clamp(natural_w, element, "W")
        laid.height = h if h is not None else _clamp(natural_h, element, "H")
        return laid

    def _columns(self, table: ET.Element, width: float) -> list[float]:
        if id(table) in self.widths:
            return self.widths[id(table)]
        widths = [_measure(c) if c != "-1" else -1.0 for c in (table.get("columnWidths") or "").split()]
        if not widths or any(w < 0 for w in widths):
            raise XFAError("The form has a table with column widths ARMS can't work out.")
        return widths

    def _lay_row(self, row: ET.Element, columns: list[float]) -> _Laid:
        cells: list[tuple[float, float, ET.Element]] = []
        column = 0
        for kid in self._instances(row):
            span = int(kid.get("colSpan") or 1)
            span = len(columns) - column if span < 0 else span
            width = sum(columns[column : column + span])
            cells.append((sum(columns[:column]), width, kid))
            column += span
        # Every cell takes the height of the row's tallest.
        tallest = max((self.lay(kid, size=(width, None)).height for _, width, kid in cells), default=0.0)
        height = _measure(row.get("h")) if row.get("h") else _clamp(tallest, row, "H")
        laid = _Laid(row, sum(columns), height)
        for x, width, kid in cells:
            laid.children.append((x, 0.0, self.lay(kid, size=(width, height))))
        return laid

    # --- Text of elements ---

    def floating(self, reference: str) -> str:
        """The value of a floating field put into text (page numbers)."""
        element = self.ids.get(reference.lstrip("#"))
        if element is None:
            return ""
        scripts = " ".join("".join(s.itertext()) for s in element.iter() if _tag(s) == "script")
        if re.search(r"\b(pageCount|sheetCount)\s*\(", scripts):
            return str(self.page_count)
        if re.search(r"\b(page|sheet)\s*\(", scripts):
            return str(self.page_number)
        value = _child(element, "value")
        return "".join(value.itertext()).strip() if value is not None else ""

    def text(self, element: ET.Element, width: float | None) -> _Text | None:
        font, para = _font(_child(element, "font")), _para(_child(element, "para"))
        ui = _ui(element)
        if _tag(element) == "field" and ui is not None and _tag(ui) in ("checkButton", "button", "signature", "imageEdit", "barcode"):
            return None
        paragraphs = _value_text(_child(element, "value"), font, para, self.floating)
        if paragraphs is None and ui is not None and _tag(ui) == "choiceList":
            return None
        if paragraphs is None:
            return None
        return _layout_text(paragraphs, width)

    def caption_text(self, element: ET.Element, width: float | None) -> _Text | None:
        caption = _child(element, "caption")
        if caption is None:
            return None
        font = _font(_child(caption, "font"), _font(_child(element, "font")))
        para = _para(_child(caption, "para"), _para(_child(element, "para")))
        paragraphs = _value_text(_child(caption, "value"), font, para, self.floating)
        return _layout_text(paragraphs, width) if paragraphs else None


def _occurrences(element: ET.Element) -> int:
    occur = _child(element, "occur")
    if occur is None or _tag(element) not in ("subform", "subformSet"):
        return 1
    least = int(occur.get("min") or 1)
    most = int(occur.get("max") or 1)
    count = int(occur.get("initial") or least)
    if most >= 0:
        count = min(count, max(most, least))
    return max(0, min(count, 50))


def _repeats(element: ET.Element) -> bool:
    """Whether a subform can repeat beyond its initial count."""
    return _room(element, 0) > 0


def _room(element: ET.Element, extra: int) -> int:
    """How many more instances of a subform its occur allows."""
    occur = _child(element, "occur")
    if occur is None:
        return 0
    most = int(occur.get("max") or 1)
    limit = _MAX_INSTANCES if most < 0 else min(most, _MAX_INSTANCES)
    return max(0, limit - _occurrences(element) - extra)


def _insets(margin: ET.Element | None) -> tuple[float, float, float, float]:
    """left, top, right, bottom."""
    if margin is None:
        return 0.0, 0.0, 0.0, 0.0
    return tuple(_measure(margin.get(name)) for name in ("leftInset", "topInset", "rightInset", "bottomInset"))  # type: ignore[return-value]


def _clamp(value: float, element: ET.Element, axis: str) -> float:
    least = _measure(element.get("min" + axis)) if element.get("min" + axis) else 0.0
    value = max(value, least)
    most = element.get("max" + axis)
    if most and _measure(most) > 0:
        value = min(value, _measure(most))
    return value


def _anchor(element: ET.Element, x: float, y: float, laid: _Laid) -> tuple[float, float]:
    anchor = element.get("anchorType", "topLeft")
    if anchor == "topLeft":
        return x, y
    vertical = {"top": 0, "middle": 0.5, "bottom": 1}
    horizontal = {"Left": 0, "Center": 0.5, "Right": 1}
    match = re.fullmatch(r"(top|middle|bottom)(Left|Center|Right)", anchor)
    if not match:
        return x, y
    return x - laid.width * horizontal[match.group(2)], y - laid.height * vertical[match.group(1)]


def _ui(element: ET.Element) -> ET.Element | None:
    ui = _child(element, "ui")
    if ui is None:
        return None
    return next((kid for kid in ui if _tag(kid) not in ("picture", "extras")), None)


# --- Drawing ---


class _Painter:
    def __init__(self, out: pdf.PDF, page_height: float, number: int, count: int, form: _Form) -> None:
        self.out = out
        self.height = page_height
        self.form = form
        form.page_number = number
        form.page_count = count

    def paint(self, laid: _Laid, x: float, y: float) -> None:
        element = laid.element
        name = _tag(element)
        if name in _CONTAINERS:
            if _printed(element):
                self.border(_child(element, "border"), x, y, laid.width, laid.height)
            if _visible(element):
                for dx, dy, kid in laid.children:
                    self.paint(kid, x + dx, y + dy)
            return
        if not _printed(element):
            return
        self.border(_child(element, "border"), x, y, laid.width, laid.height)
        margin = _insets(_child(element, "margin"))
        box = (x + margin[0], y + margin[1], laid.width - margin[0] - margin[2], laid.height - margin[1] - margin[3])
        if name == "draw":
            self.draw(element, laid, x, y, box)
        else:
            self.field(element, box)

    def draw(self, element: ET.Element, laid: _Laid, x: float, y: float, box) -> None:
        value = _child(element, "value")
        content = value[0] if value is not None and len(value) else None
        kind = _tag(content) if content is not None else None
        if kind == "line":
            self.line(content, x, y, laid.width, laid.height)
        elif kind == "rectangle":
            self.rectangle(content, x, y, laid.width, laid.height)
        else:
            text = self.form.text(element, box[2])
            if text:
                self.text(text, box)

    def field(self, element: ET.Element, box) -> None:
        ui = _ui(element)
        kind = _tag(ui) if ui is not None else "textEdit"
        caption = _child(element, "caption")
        place, reserve = self.form._caption_size(element, box[2])
        widget = box
        if caption is not None and _visible(caption) and kind != "button":
            cx, cy, cw, ch = box
            if place in ("left", "inline"):
                caption_box, widget = (cx, cy, reserve, ch), (cx + reserve, cy, cw - reserve, ch)
            elif place == "right":
                caption_box, widget = (cx + cw - reserve, cy, reserve, ch), (cx, cy, cw - reserve, ch)
            elif place == "top":
                caption_box, widget = (cx, cy, cw, reserve), (cx, cy + reserve, cw, ch - reserve)
            else:
                caption_box, widget = (cx, cy + ch - reserve, cw, reserve), (cx, cy, cw, ch - reserve)
            margin = _insets(_child(caption, "margin"))
            caption_box = _shrink(caption_box, margin)
            text = self.form.caption_text(element, caption_box[2])
            if text and reserve:
                self.text(text, caption_box)
        if ui is not None:
            if kind != "checkButton":  # whose border is the box's own
                self.border(_child(ui, "border"), *widget)
            widget = _shrink(widget, _insets(_child(ui, "margin")))
        if kind == "checkButton":
            self.check_button(element, ui, widget)
        elif kind == "button":
            text = self.form.caption_text(element, widget[2])
            if text:
                self.text(text, widget)
        else:
            text = self.form.text(element, widget[2])
            if text:
                self.text(text, widget)

    def check_button(self, element: ET.Element, ui: ET.Element, box) -> None:
        size = _measure(ui.get("size"), 10.0)
        para = _para(_child(element, "para"))
        x = box[0] + {"center": (box[2] - size) / 2, "right": box[2] - size}.get(para.h_align, 0)
        y = box[1] + {"middle": (box[3] - size) / 2, "bottom": box[3] - size}.get(para.v_align, 0)
        border = _child(ui, "border")
        if border is None:
            self.out.rectangle(x, self.height - y - size, size, size, line_width=0.5)
        elif _visible(border):
            self.border(border, x, y, size, size, round_=ui.get("shape") == "round")
        value = _child(element, "value")
        on = [i.text or "" for i in _children(_child(element, "items"), "text")[:1]] or ["1"]
        current = "".join(value.itertext()).strip() if value is not None else ""
        if current and current == on[0].strip():
            inset = size * 0.2
            left, top, right, bottom = x + inset, y + inset, x + size - inset, y + size - inset
            self.out.line(left, self.height - top, right, self.height - bottom, width=size / 10)
            self.out.line(left, self.height - bottom, right, self.height - top, width=size / 10)

    # --- Shapes ---

    def border(self, border: ET.Element | None, x: float, y: float, w: float, h: float, round_: bool = False) -> None:
        if border is None or not _visible(border):
            return
        edges = _expand(_children(border, "edge"))
        corners = _expand(_children(border, "corner"))
        fill = _child(border, "fill")
        self.box(edges, corners, fill, x, y, w, h, round_)

    def rectangle(self, rectangle: ET.Element, x: float, y: float, w: float, h: float) -> None:
        edges = _expand(_children(rectangle, "edge"))
        corners = _expand(_children(rectangle, "corner"))
        self.box(edges, corners, _child(rectangle, "fill"), x, y, w, h, False)

    def box(self, edges, corners, fill, x, y, w, h, round_) -> None:
        bottom = self.height - y - h
        # A corner is only rounded with join="round": the default, square,
        # ignores its radius, as Adobe does (pdf.js rounds them anyway).
        corner = corners[0]
        round_corner = corner is not None and _visible(corner) and corner.get("join") == "round"
        radius = _measure(corner.get("radius")) if round_corner else 0.0
        if round_:
            radius = min(w, h) / 2
        if fill is not None and _visible(fill):
            pattern = next((_tag(k) for k in fill if _tag(k) != "color"), "solid")
            if pattern not in ("solid", "extras"):
                raise XFAError("The form has a shading ARMS can't draw yet.")
            self.out.rectangle(x, bottom, w, h, fill=_rgb(fill, (1.0, 1.0, 1.0)), radius=radius)
        shown = [e is None or _visible(e) for e in edges]
        widths = [_thickness(e) for e in edges]
        for edge in edges:
            _check_edge(edge)
        if radius and all(shown) and len(set(widths)) == 1:
            self.out.rectangle(x, bottom, w, h, line_width=widths[0], radius=radius)
            return
        # top, right, bottom, left
        segments = ((x, y, x + w, y), (x + w, y, x + w, y + h), (x, y + h, x + w, y + h), (x, y, x, y + h))
        for visible, width, (x1, y1, x2, y2), edge in zip(shown, widths, segments, edges):
            if visible and width > 0:
                self.out.line(x1, self.height - y1, x2, self.height - y2, width, cap=2, gray=_gray(edge))

    def line(self, line: ET.Element, x: float, y: float, w: float, h: float) -> None:
        edge = _child(line, "edge")
        if edge is not None and not _visible(edge):
            return
        _check_edge(edge)
        width = _thickness(edge)
        if w == 0 or h == 0:
            x1, y1, x2, y2 = x, y, x + w, y + h
        elif line.get("slope", "\\") == "/":
            x1, y1, x2, y2 = x, y + h, x + w, y
        else:
            x1, y1, x2, y2 = x, y, x + w, y + h
        self.out.line(x1, self.height - y1, x2, self.height - y2, width, gray=_gray(edge))

    def text(self, text: _Text, box) -> None:
        x, y, w, h = box
        top = y + {"middle": (h - text.height) / 2, "bottom": h - text.height}.get(text.lines[0].para.v_align if text.lines else "top", 0)
        for line in text.lines:
            top += line.space_above
            para = line.para
            left = x + para.margin_left + line.indent
            room = w - para.margin_left - para.margin_right - line.indent
            # A line too long for its box starts at the left, as in Adobe.
            if para.h_align == "center":
                left += max(0.0, room - line.width) / 2
            elif para.h_align == "right":
                left += max(0.0, room - line.width)
            baseline = self.height - (top + line.ascent)
            for segment, font in line.segments:
                if segment.strip():
                    self.out.text(
                        left, baseline, segment, font.size, font.bold, font.italic,
                        scale=font.scale, family=font.family,
                    )  # fmt: skip
                    if font.underline:
                        under = baseline - font.size * 0.1
                        self.out.line(left, under, left + font.width(segment), under, width=font.size * 0.05)
                left += font.width(segment)
            top += line.height + line.space_below


def _shrink(box, insets):
    x, y, w, h = box
    return (x + insets[0], y + insets[1], max(0.0, w - insets[0] - insets[2]), max(0.0, h - insets[1] - insets[3]))


def _expand(items: list[ET.Element]) -> list[ET.Element | None]:
    """Four edges or corners (top, right, bottom, left): missing ones repeat the last given."""
    if not items:
        return [None] * 4
    return [items[i] if i < len(items) else items[-1] for i in range(4)]


def _thickness(edge: ET.Element | None) -> float:
    return _measure(edge.get("thickness") if edge is not None else None, 0.5)


def _gray(edge: ET.Element | None) -> float:
    red, green, blue = _rgb(edge)
    return round(0.299 * red + 0.587 * green + 0.114 * blue, 3)


def _check_edge(edge: ET.Element | None) -> None:
    stroke = edge.get("stroke", "solid") if edge is not None else "solid"
    if stroke not in ("solid", "lowered", "raised", "etched", "embossed"):
        raise XFAError(f"The form has {stroke} lines, which ARMS can't draw yet.")


