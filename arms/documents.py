"""Other PDFs kept in ARMS to print, such as SOPs and blank forms.

They're files in a `documents` folder next to the database (so /opt/arms/documents
normally), shared by every account like the rest of that folder. Not in the
database, so that the daily backups stay small; they aren't backed up.
"""

from __future__ import annotations

import errno
import os
import re
import zlib
from dataclasses import dataclass
from pathlib import Path

from arms import pdf_read, storage, xfa

MAX_SIZE = 100_000_000  # bytes


class DocumentError(Exception):
    """The message is fit to show to the user."""


def documents_dir(db_path: Path, name: str = "documents") -> Path:
    return db_path.parent / name


def make_documents_dir(db_path: Path, name: str = "documents") -> Path:
    folder = documents_dir(db_path, name)
    if not folder.is_dir():
        folder.mkdir(mode=0o700, exist_ok=True)
        storage.share(folder)
    return folder


def list_documents(folder: Path) -> list[Path]:
    """The PDFs in the folder, by name."""
    try:
        paths = [path for path in folder.iterdir() if path.suffix.lower() == ".pdf" and path.is_file()]
    except OSError:
        return []  # none imported yet
    return sorted(paths, key=lambda path: path.name.casefold())


def safe_name(name: str) -> str:
    """A file name made from one that came from a drive or phone, which could be
    anything: no folders, no hidden files, nothing a terminal would act on."""
    name = re.split(r"[/\\]", name)[-1]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "-", name).strip(" .")
    stem = re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE).strip(" .")[:120]
    return f"{stem or 'document'}.pdf"


def is_pdf(data: bytes) -> bool:
    # Readers allow some junk before the header; so does CUPS.
    return b"%PDF-" in data[:1024]


_PAGES = re.compile(rb"/Type\s*/Pages(?![A-Za-z0-9])")
_OBJECT_STREAM = re.compile(rb"/Type\s*/ObjStm(?![A-Za-z0-9])")
_COUNT = re.compile(rb"/Count\s+(\d+)")
_MAX_INFLATED = 50_000_000  # bytes, for one object stream


def page_count(data: bytes) -> int | None:
    """How many pages a PDF has, or None if that can't be told, as in some
    encrypted ones. It's the /Count of its page tree's top: the largest, as
    each part of the tree counts the pages below it. Newer PDFs keep the tree
    in compressed object streams, which are only looked into if needed."""
    count = _largest_count(data)
    if count is None:
        for inflated in _object_streams(data):
            found = _largest_count(inflated)
            if found is not None:
                count = max(count or 0, found)
    return count or None


_NEEDS_RENDERING = re.compile(rb"/NeedsRendering\s+true")


def adobe_only(data: bytes) -> bool:
    """Whether it's a dynamic XFA form, as many official Army forms are (DA
    2062, 2404, 3161, ...). Only Adobe Reader can draw those: their one real
    page just says to install it, and that's what anything else prints. The
    catalog marks them with /NeedsRendering, which encrypted ones also keep
    readable unless it's in an object stream."""
    return bool(_NEEDS_RENDERING.search(data)) or any(
        _NEEDS_RENDERING.search(inflated) for inflated in _object_streams(data)
    )


def _object_streams(data: bytes):
    """The contents of the compressed object streams that can be read."""
    for match in _OBJECT_STREAM.finditer(data):
        span = _dictionary(data, match.start())
        stream = span and re.match(rb"\s*stream\r?\n", data[span[1] : span[1] + 20])
        if not stream:
            continue
        start = span[1] + stream.end()
        try:
            yield zlib.decompressobj().decompress(data[start : data.find(b"endstream", start)], _MAX_INFLATED)
        except zlib.error:
            continue  # not compressed with Flate, or encrypted


@dataclass
class Drawing:
    """What prints for a PDF: itself, or for a form only Adobe Reader opens,
    the copy ARMS draws (arms.xfa), or nothing if it can't be drawn."""

    data: bytes | None
    adobe_only: bool
    problem: str = ""  # why an Adobe-only form can't be drawn

    @property
    def pages(self) -> int | None:
        return page_count(self.data) if self.data else None


def drawing(data: bytes, title: str) -> Drawing:
    if not adobe_only(data):
        return Drawing(data, False)
    try:
        return Drawing(xfa.render(data, title), True)
    except (xfa.XFAError, pdf_read.PDFReadError) as exc:
        return Drawing(None, True, str(exc))
    except Exception:  # noqa: BLE001 - whatever else it trips on, the form just can't be printed
        return Drawing(None, True, "ARMS couldn't work out how to draw it.")


@dataclass
class Info:
    pages: int | None  # of what prints, if it does
    adobe_only: bool
    printable: bool


_info_cache: dict[tuple[str, int, int], Info] = {}


def info(path: Path) -> Info | None:
    """Pages, and whether it prints, of a stored document, or None if it
    can't be read. Remembered for as long as the file stays the same, as the
    list shows them for every document."""
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if key not in _info_cache:
            found = drawing(path.read_bytes(), path.stem)
            _info_cache[key] = Info(found.pages, found.adobe_only, found.data is not None)
    except OSError:
        return None
    return _info_cache[key]


def _largest_count(data: bytes) -> int | None:
    counts = []
    for match in _PAGES.finditer(data):
        span = _dictionary(data, match.start())
        if span:
            # /Count of this dictionary itself, not of one inside it.
            if found := _COUNT.search(_top_level(data[span[0] : span[1]])):
                counts.append(int(found[1]))
    return max(counts, default=None)


def _dictionary(data: bytes, position: int, reach: int = 65536) -> tuple[int, int] | None:
    """Where the << >> dictionary around position starts and ends."""
    depth, index = 0, position
    low = max(0, position - reach)
    while True:
        index = max(data.rfind(b"<<", low, index), data.rfind(b">>", low, index))
        if index < 0:
            return None
        if data[index : index + 2] == b">>":
            depth += 1
        elif depth:
            depth -= 1
        else:
            break
    start, depth, index = index, 0, index
    high = min(len(data), position + reach)
    while index < high:
        if data[index : index + 2] == b"<<":
            depth += 1
            index += 2
        elif data[index : index + 2] == b">>":
            depth -= 1
            index += 2
            if not depth:
                return start, index
        else:
            index += 1
    return None


def _top_level(dictionary: bytes) -> bytes:
    """A dictionary without the ones inside it."""
    kept, depth, index = bytearray(), 0, 0
    while index < len(dictionary):
        pair = dictionary[index : index + 2]
        if pair in (b"<<", b">>"):
            depth += 1 if pair == b"<<" else -1
            index += 2
            continue
        if depth == 1:
            kept.append(dictionary[index])
        index += 1
    return bytes(kept)


def import_data(data: bytes, name: str, folder: Path) -> Path:
    """Store a PDF as `name`, or with a number added if that's taken. Returns
    the new file."""
    if not is_pdf(data):
        raise DocumentError(f"{safe_name(name)} isn't a PDF.")
    if len(data) > MAX_SIZE:
        raise DocumentError(f"{safe_name(name)} is too big (over {MAX_SIZE // 1_000_000} MB).")
    stem = safe_name(name)[: -len(".pdf")]
    path = folder / f"{stem}.pdf"
    number = 2
    while True:
        try:
            with path.open("xb") as file:  # "x": someone else may be importing too
                try:
                    file.write(data)
                    file.flush()
                except OSError:
                    path.unlink(missing_ok=True)
                    raise
            break
        except FileExistsError:
            path = folder / f"{stem}-{number}.pdf"
            number += 1
        except OSError as exc:
            raise DocumentError(f"Could not import {path.name}: {exc.strerror or exc}") from None
    storage.share(path)
    return path


def import_all(files: list[tuple[Path, str]], folder: Path) -> list[Path]:
    """Import (file, name) pairs, or none of them if one won't do."""
    if not files:
        raise DocumentError("Those PDFs aren't there any more.")
    for path, name in files:
        check_file(path, name)
    return [import_file(path, folder, name) for path, name in files]


def check_file(source: Path, name: str | None = None) -> None:
    """Raise DocumentError unless import_file() would take it, so that a batch
    can be checked before any of it is imported."""
    name = safe_name(name or source.name)
    try:
        if source.stat().st_size > MAX_SIZE:
            raise DocumentError(f"{name} is too big (over {MAX_SIZE // 1_000_000} MB).")
        with source.open("rb") as file:
            start = file.read(1024)
    except IsADirectoryError:
        raise DocumentError(f"{source} is a folder. Enter the PDF's file name.") from None
    except FileNotFoundError:
        raise DocumentError(f"There's no file {source}.") from None
    except OSError as exc:
        raise DocumentError(f"Could not read {source}: {exc.strerror or exc}") from None
    if not is_pdf(start):
        raise DocumentError(f"{name} isn't a PDF.")


def import_file(source: Path, folder: Path, name: str | None = None) -> Path:
    check_file(source, name)
    try:
        data = source.read_bytes()
    except IsADirectoryError:
        raise DocumentError(f"{source} is a folder. Enter the PDF's file name.") from None
    except FileNotFoundError:
        raise DocumentError(f"There's no file {source}.") from None
    except OSError as exc:
        raise DocumentError(f"Could not read {source}: {exc.strerror or exc}") from None
    return import_data(data, name or source.name, folder)


def import_message(paths: list[Path]) -> str:
    """What to tell about an import, warning about forms ARMS can't print."""
    count = len(paths)
    message = f"Imported {paths[0].name}." if count == 1 else f"Imported {count} PDFs."
    found = {path: info(path) for path in paths}
    adobe = [path.name for path in paths if found[path] and found[path].adobe_only and not found[path].printable]
    if adobe:
        names = ", ".join(adobe) if len(adobe) <= 3 else f"{len(adobe)} of them"
        one = len(adobe) == 1
        message += (
            f" {names} only {'opens' if one else 'open'} in Adobe Reader, and ARMS can't draw "
            f"{'it' if one else 'them'}, so ARMS can save {'it' if one else 'them'} but not print "
            f"{'it' if one else 'them'}."
        )
    return message


def read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        raise DocumentError(f"{path.name} isn't there any more. Someone may have deleted it.") from None


def delete(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise DocumentError(f"Could not delete {path.name}: {exc.strerror or exc}") from None


def rename(path: Path, new_name: str) -> Path:
    """Give a document another name, never one that's taken. Returns where it is now."""
    # Slashes are part of the name typed here, not folders.
    if not re.sub(r"\.pdf$", "", new_name.strip(), flags=re.IGNORECASE).strip(" ."):
        raise DocumentError("Enter a name.")
    target = path.with_name(safe_name(re.sub(r"[/\\]", "-", new_name)))
    if target.name == path.name:
        return path
    if not path.is_file():
        raise DocumentError(f"{path.name} isn't there any more. Someone may have deleted it.")
    try:
        try:
            os.link(path, target)  # unlike a rename, never replaces an existing file
        except FileExistsError:
            if target.name.casefold() != path.name.casefold() or not os.path.samefile(path, target):
                raise
            path.rename(target)  # only the case changed, on a folder that ignores it
            return target
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK):
                raise
            # A file system without hard links, such as one given with --db-path.
            if target.exists():
                raise FileExistsError from None
            path.rename(target)
            return target
        path.unlink()
    except FileExistsError:
        raise DocumentError(f"There's already a document named {target.name}.") from None
    except OSError as exc:
        raise DocumentError(f"Could not rename {path.name}: {exc.strerror or exc}") from None
    return target


# --- Browsing for PDFs to import ---


@dataclass
class Entry:
    """A file or folder, for browsing."""

    key: str  # where it is; here, its full path
    name: str
    is_folder: bool
    size: int


def list_folder(folder: Path, follow_links: bool = True) -> list[Entry]:
    """Everything in a folder, unsorted. See folders_and_pdfs()."""
    entries = []
    try:
        with os.scandir(folder) as listing:
            for item in listing:
                try:
                    is_folder = item.is_dir(follow_symlinks=follow_links)
                    if is_folder or item.is_file(follow_symlinks=follow_links):
                        size = 0 if is_folder else item.stat(follow_symlinks=follow_links).st_size
                        entries.append(Entry(str(folder / item.name), item.name, is_folder, size))
                except OSError:
                    continue  # a broken link, or gone since it was listed
    except OSError as exc:
        raise DocumentError(f"Could not open {folder}: {exc.strerror or exc}") from None
    return entries


def folders_and_pdfs(entries: list) -> list:
    """Folders first, then PDFs, by name. Hidden ones, such as other systems'
    .Trashes, are left out."""
    entries = [
        entry for entry in entries
        if not entry.name.startswith(".") and (entry.is_folder or entry.name.lower().endswith(".pdf"))
    ]  # fmt: skip
    return sorted(entries, key=lambda entry: (not entry.is_folder, entry.name.casefold()))
