"""Regulations and other publications, kept to read and search in ARMS.

They're PDFs in a `publications` folder next to the database (so
/opt/arms/publications normally), stored like arms.documents' ones. Their text
comes from `pdftotext`, part of poppler. That's optional, like CUPS: without
it, publications can still be kept and printed.

Reading and searching block on that program, so call them from a thread.
"""

from __future__ import annotations

import os
import re
import statistics
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from arms import documents

FOLDER = "publications"
TIMEOUT = 120  # seconds, for one publication
MAX_RESULTS = 500  # pages

# Typographic characters that nobody types in a search, and that the fonts of
# a screen without a desktop may lack. "AR 190-11" is printed with a dash.
_PLAIN = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2026": "...",
    "\u00a0": " ", "\u00ad": "", "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl",
    "\ufb03": "ffi", "\ufb04": "ffl",
})  # fmt: skip
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
# How a paragraph or list item starts: "a.", "(1)", "3-2.", "Chapter 4", a bullet.
_NEW_ITEM = re.compile(r"\(?[A-Za-z0-9]{1,3}[.)]\s|\d+-\d+\.|[A-Z]-\d+\.|[\u2022*-]\s|(?:Chapter|Section|Appendix|Table|Figure)\s")


class PublicationError(Exception):
    """The message is fit to show to the user."""


def pages(path: Path) -> list[str]:
    """The text of each page. Remembered for as long as the file stays the same."""
    try:
        stat = path.stat()
    except OSError:
        raise PublicationError(f"{path.name} isn't there any more. Someone may have deleted it.") from None
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _cache.get(path)
    if cached is None or cached[0] != stamp:
        cached = _cache[path] = (stamp, _extract(path))
    return cached[1]


_cache: dict[Path, tuple[tuple[int, int], list[str]]] = {}


def _extract(path: Path) -> list[str]:
    try:
        # Without -layout: that keeps columns side by side, so older
        # regulations would read straight across both.
        result = subprocess.run(
            ["pdftotext", "-q", "-enc", "UTF-8", str(path.absolute()), "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT,
            env={**os.environ, "LC_ALL": "C"},
            start_new_session=True,  # nothing may write over the screen
        )
    except FileNotFoundError:
        raise PublicationError(
            "Reading publications needs the 'pdftotext' command: install poppler-utils (Debian, "
            "Fedora) or poppler (Arch). They can still be printed."
        ) from None
    except subprocess.TimeoutExpired:
        raise PublicationError(f"Reading {path.name} took too long.") from None
    except OSError as exc:
        raise PublicationError(f"Could not read {path.name}: {exc.strerror or exc}") from None
    if result.returncode != 0:
        raise PublicationError(f"Could not read the text of {path.name}. It can still be printed.")
    texts = result.stdout.decode("utf-8", errors="replace").split("\f")
    if len(texts) > 1:
        texts.pop()  # each page ends with one
    texts = [_tidy(text) for text in texts]
    if not any(texts):
        raise PublicationError(
            f"{path.name} has no text to show or search, so it's probably a scan. It can still be printed."
        )
    return texts


def _tidy(text: str) -> str:
    """Plain characters, and paragraphs on one line, as they get wrapped to
    the screen's width. A short line is the end of one, a heading or a table's
    cell, so it's left alone."""
    text = _CONTROL.sub("", text.translate(_PLAIN))
    blocks = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        # Not the longest line: pdftotext sometimes runs two together.
        full = statistics.median_high(map(len, lines)) * 0.75 if lines else 0
        joined: list[str] = []
        previous = ""
        for line in lines:
            if len(previous) >= max(full, 40) and not _NEW_ITEM.match(line):
                joined[-1] += " " + line
            else:
                joined.append(line)
            previous = line
        if joined:
            blocks.append("\n".join(joined))
    return "\n\n".join(blocks)


def find(text: str, query: str) -> list[tuple[int, int]]:
    """Where the query is in a page's text, ignoring case and line breaks.
    Hyphens may be missing there or be followed by a space, as pdftotext takes
    them out where a line ends in one ("two-person" becomes "twoperson")."""
    words = query.translate(_PLAIN).split()
    if not words:
        return []
    pattern = r"\s+".join(re.escape(word).replace(r"\-", r"(?:-\s?)?") for word in words)
    # A lone hyphen would match everywhere, with nothing to show.
    return [match.span() for match in re.finditer(pattern, text, re.IGNORECASE) if match[0]]


@dataclass
class Result:
    path: Path
    page: int  # from 1
    count: int  # on that page
    excerpt: str  # around the first one


@dataclass
class Results:
    found: list[Result] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # what couldn't be searched, and why
    cut_off: bool = False  # there were more than MAX_RESULTS


def search(folder: Path, query: str) -> Results:
    """Every page with the query on it, in every publication."""
    results = Results()
    for path in documents.list_documents(folder):
        try:
            texts = pages(path)
        except PublicationError as exc:
            results.problems.append(str(exc))
            continue
        for number, text in enumerate(texts, start=1):
            spans = find(text, query)
            if not spans:
                continue
            if len(results.found) == MAX_RESULTS:
                results.cut_off = True
                return results
            results.found.append(Result(path, number, len(spans), _excerpt(text, *spans[0])))
    return results


def _excerpt(text: str, start: int, end: int) -> str:
    # Little before it, so that it's still on an 80-column screen.
    low, high = max(0, start - 12), min(len(text), end + 60)
    excerpt = " ".join(text[low:high].split())
    return f"{'...' if low else ''}{excerpt}{'...' if high < len(text) else ''}"
