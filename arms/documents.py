"""Other PDFs kept in ARMS to print, such as SOPs and blank forms.

They're files in a `documents` folder next to the database (so /opt/arms/documents
normally), shared by every account like the rest of that folder. Not in the
database, so that the daily backups stay small; they aren't backed up.
"""

from __future__ import annotations

import re
from pathlib import Path

from arms import storage

MAX_SIZE = 100_000_000  # bytes


class DocumentError(Exception):
    """The message is fit to show to the user."""


def documents_dir(db_path: Path) -> Path:
    return db_path.parent / "documents"


def make_documents_dir(db_path: Path) -> Path:
    folder = documents_dir(db_path)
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
