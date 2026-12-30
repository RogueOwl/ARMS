"""The arms room compliance checklist, and what was marked on it.

The checklist is derived from two controlled regulations, while ARMS's source
and packages are public. So it's only kept encrypted (compliance.dat), and it
opens with the regulations themselves: the key is worked out from every byte
of both PDFs, which have to be in the publications folder. The results are
encrypted with it too, as they list the room's weaknesses, also in backups.

That's also why nothing of its text may be put in the source, the tests or the
documentation. scripts/compliance.py is for changing it.
"""

from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import re
import secrets
import zlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from arms import db, documents
from arms.aes import AES

DATA = Path(__file__).with_name("compliance.dat")
MAX_NOTE = 300
RESULTS = ("GO", "NO-GO", "N/A")
_MARK_SIZE = 1536  # fits the longest note, so that a mark's size says nothing about it


@dataclass(frozen=True)
class Document:
    name: str
    edition: str
    size: int
    sha256: str


# Both are needed. Their checksums can be public: the key is another hash,
# which can only be worked out from the documents' contents.
DOCUMENTS = (
    Document("AR 190-11", "17 January 2019", 1006651, "31fd269d1ee7861fe73aeb400a9cd9ef2a920e1d99419f71edfd4d7d5877cfe0"),
    Document("AR 190-13", "15 April 2026", 1517208, "b1da1694f9224d2b9d6cfccf01526ded3f3a44167377f42dd3838f4212b5a5f4"),
)


class Locked(Exception):
    """The message is fit to show to the user."""


# -- encryption: AES-256-CBC, then HMAC-SHA256 over all of it --


def _hash(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def seal(key: bytes, data: bytes, context: str) -> bytes:
    """context says what it's for: it only opens again with the same one."""
    iv = secrets.token_bytes(16)
    padding = 16 - len(data) % 16
    sealed = iv + AES(_hash(key, b"encrypt")).encrypt_cbc(data + bytes([padding]) * padding, iv)
    return sealed + _hash(_hash(key, b"authenticate " + context.encode()), sealed)


def unseal(key: bytes, sealed: bytes, context: str) -> bytes:
    """Raises ValueError if it was made with another key, or changed since."""
    sealed, tag = sealed[:-32], sealed[-32:]
    if len(sealed) < 32 or not hmac.compare_digest(
        tag, _hash(_hash(key, b"authenticate " + context.encode()), sealed)
    ):
        raise ValueError("wrong key, or damaged")
    data = AES(_hash(key, b"encrypt")).decrypt_cbc(sealed[16:], sealed[:16])
    return data[: -data[-1]]


# -- the documents --

# path: (what tells whether it changed, its checksum, its part of the key)
_files: dict[Path, tuple[tuple, str, bytes]] = {}


def _read(path: Path) -> tuple[str, bytes] | None:
    """A file's checksum and part of the key, remembered until it changes."""
    try:
        info = path.stat()
        stamp = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if path not in _files or _files[path][0] != stamp:
            data = path.read_bytes()
            _files[path] = (stamp, hashlib.sha256(data).hexdigest(), _hash(b"ARMS compliance checklist", data))
    except OSError:
        return None
    return _files[path][1:]


def find_file(folder: Path, size: int, sha256: str) -> Path | None:
    """The PDF with these contents, whatever it's called."""
    for path in documents.list_documents(folder):
        try:
            if path.stat().st_size != size:
                continue
        except OSError:
            continue
        found = _read(path)
        if found and found[0] == sha256:
            return path
    return None


def document_key(folder: Path) -> bytes:
    """The key, or Locked if one of the documents isn't there."""
    parts = []
    problems = []
    for document in DOCUMENTS:
        path = find_file(folder, document.size, document.sha256)
        found = _read(path) if path else None
        if found:
            parts.append(found[1])
            continue
        others = [p.name for p in documents.list_documents(folder) if document.name.split()[-1] in p.name]
        problems.append(
            f"{document.name} of {document.edition}: "
            + (f"{others[0]} is a different edition or copy." if others else "not there.")
        )
    if problems:
        raise Locked(
            "This checklist only opens when the Publications screen has the original "
            f"{' and '.join(document.name for document in DOCUMENTS)}.\n\n" + "\n".join(problems)
        )
    return _hash(b"ARMS compliance checklist", b"".join(parts))


# -- the checklist --


@dataclass(frozen=True)
class Reference:
    publication: str  # its key in Checklist.publications
    paragraph: str
    page: int
    phrase: str  # words from that paragraph


# In the texts: {190-11|3-8d(1)|25|words from there}, or {#Title of a check}.
_REFERENCE = re.compile(r"\{([^{}|#]+)\|([^{}|]+)\|(\d+)\|([^{}]+)\}")
_ITEM = re.compile(r"\{#([^{}]+)\}")


@dataclass(frozen=True)
class Item:
    id: str  # stays the same when others are added; says nothing about it
    number: str
    section: str
    intro: str  # about the whole section
    title: str
    check: str
    when: str
    every: int  # months until it's due again, or 0 if it isn't on a schedule
    applies: str
    now: bool  # to be fixed before leaving the room
    references: tuple[Reference, ...]
    fix: tuple[str, ...]


@dataclass
class Mark:
    result: str = ""  # one of RESULTS, or "" for not checked
    note: str = ""
    by: str = ""
    at: str = ""
    done: str = ""  # when it was last done, for a check on a schedule


def add_months(day: str, months: int) -> str:
    """The same day of a later month, or that month's last one."""
    start = date.fromisoformat(day)
    years, month = divmod(start.month - 1 + months, 12)
    year = start.year + years
    return date(year, month + 1, min(start.day, calendar.monthrange(year, month + 1)[1])).isoformat()


def last_done(item: Item, mark: Mark) -> str:
    if not item.every:
        return ""
    # Results from before ARMS asked for the date only have the day they were marked.
    return mark.done or (mark.at if mark.result == "GO" else "")


def due(item: Item, mark: Mark) -> str:
    """When it has to be done again. Not for a NO-GO, which is to be fixed
    now, nor for one that doesn't apply."""
    done = last_done(item, mark)
    return add_months(done, item.every) if done and mark.result in ("GO", "") else ""


def is_overdue(item: Item, mark: Mark) -> bool:
    """Due today isn't overdue, as with sign-outs."""
    return "" < due(item, mark) < db.now_str()


class Checklist:
    def __init__(self, key: bytes, data: dict) -> None:
        self._key = key
        self._marks: dict[str, tuple[bytes, Mark]] = {}  # decrypting is slow, so only once
        self.publications: dict[str, list] = data["publications"]  # key: [name, size, checksum]
        self.guides: list[dict] = data["guides"]
        self.items: list[Item] = []
        for section_number, section in enumerate(data["sections"], start=1):
            for number, item in enumerate(section["items"], start=1):
                self.items.append(
                    Item(
                        id=_hash(key, b"item " + item["title"].encode()).hex()[:16],
                        number=f"{section_number}.{number}",
                        section=section["title"],
                        intro=section["intro"],
                        title=item["title"],
                        check=item["check"],
                        when=item["when"],
                        every=item.get("every", 0),
                        applies=item["applies"],
                        now=item["now"],
                        references=tuple(self.references(" ".join(item["references"]))),
                        fix=tuple(item["fix"]),
                    )
                )
        self._numbers = {item.title: item.number for item in self.items}

    @staticmethod
    def references(text: str) -> list[Reference]:
        found = [Reference(m[1], m[2], int(m[3]), m[4]) for m in _REFERENCE.finditer(text)]
        return list(dict.fromkeys(found))

    def describe(self, reference: Reference) -> str:
        return f"{self.publications[reference.publication][0]}, {reference.paragraph}, p. {reference.page}"

    def text(self, text: str, titles: bool = False) -> str:
        """A text with its references written out. titles: name other checks
        as well as giving their number, for where they can't be looked up."""
        text = _ITEM.sub(
            lambda match: f'{self._numbers[match[1]]} "{match[1]}"' if titles else self._numbers[match[1]], text
        )
        return _REFERENCE.sub(lambda match: f"[{self.describe(self.references(match[0])[0])}]", text)

    def find_publication(self, folder: Path, reference: Reference) -> Path | None:
        """Only the edition that its page numbers are for."""
        _, size, sha256 = self.publications[reference.publication]
        return find_file(folder, size, sha256)

    # -- results --

    def marks(self, conn, items: list[Item] | None = None) -> dict[str, Mark]:
        """By item id; of all items unless given some."""
        stored = db.list_compliance_marks(conn)
        marks = {}
        for item in self.items if items is None else items:
            sealed = stored.get(item.id)
            if sealed is None:
                continue
            if item.id not in self._marks or self._marks[item.id][0] != sealed:
                try:
                    mark = Mark(**json.loads(unseal(self._key, sealed, f"mark {item.id}")))
                except (ValueError, TypeError):
                    continue  # made with earlier editions of the documents, or damaged: not checked
                self._marks[item.id] = (sealed, mark)
            marks[item.id] = self._marks[item.id][1]
        return marks

    def count_overdue(self, conn) -> int:
        items = [item for item in self.items if item.every]
        marks = self.marks(conn, items)
        return sum(is_overdue(item, marks.get(item.id, Mark())) for item in items)

    def _seal_mark(self, item: Item, mark: Mark) -> bytes:
        data = json.dumps(vars(mark), ensure_ascii=False).encode()
        data += b" " * (-len(data) % _MARK_SIZE)
        return seal(self._key, data, f"mark {item.id}")

    def set_mark(self, conn, item: Item, mark: Mark) -> None:
        if mark.result or mark.note or mark.done:
            db.set_compliance_mark(conn, item.id, self._seal_mark(item, mark))
        else:
            db.delete_compliance_mark(conn, item.id)

    def start_over(self, conn) -> None:
        """Clear the results and notes, but not when things were last done:
        a new inspection doesn't change when they're due."""
        marks = self.marks(conn)
        kept = {}
        for item in self.items:
            if done := last_done(item, marks.get(item.id, Mark())):
                kept[item.id] = self._seal_mark(item, Mark(done=done))
        db.replace_compliance_marks(conn, kept)


_opened: tuple[bytes, Checklist] | None = None


def unlock(folder: Path) -> Checklist:
    """The checklist, or Locked. Quick once it's been opened, so call it again
    each time something of it is shown: the documents may have been removed."""
    global _opened
    try:
        key = document_key(folder)
    except Locked:
        _opened = None
        raise
    if _opened is None or _opened[0] != key:
        _opened = None
        try:
            data = json.loads(zlib.decompress(unseal(key, DATA.read_bytes(), "checklist")))
        except (OSError, ValueError, zlib.error):
            raise Locked("The checklist that came with ARMS is missing or damaged. Reinstall ARMS.") from None
        _opened = (key, Checklist(key, data))
    return _opened[1]


def write(folder: Path, data: dict, target: Path = DATA) -> None:
    """For scripts/compliance.py."""
    packed = zlib.compress(json.dumps(data, ensure_ascii=False).encode(), 9)
    target.write_bytes(seal(document_key(folder), packed, "checklist"))
