"""Backups of the database file: one automatic copy a day, plus manual ones.

Copies go through SQLite's own backup API, so they're consistent even while
another ARMS session is writing. Automatic ones live in a `backups` folder next
to the database and only the newest AUTO_KEEP are kept; manual ones are never
deleted.
"""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from arms import storage

AUTO_KEEP = 14
_AUTO_NAME = re.compile(r"arms-auto-\d{4}-\d{2}-\d{2}\.db")


class BackupError(Exception):
    """A backup failed; the message is fit to show to the user."""


def backup_dir(db_path: Path) -> Path:
    return db_path.parent / "backups"


def make_backup_dir(db_path: Path) -> Path:
    folder = backup_dir(db_path)
    if not folder.is_dir():
        folder.mkdir(mode=0o700, exist_ok=True)
        storage.share(folder)
    return folder


def list_backups(folder: Path) -> list[Path]:
    """Backups in a folder, newest first."""
    try:
        return sorted(folder.glob("arms-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def is_automatic(path: Path) -> bool:
    return _AUTO_NAME.fullmatch(path.name) is not None


def copy_database(db_path: Path, folder: Path) -> Path:
    """Copy to a temporary file in folder and check it, so a half-written copy
    never ends up under a backup's name. Only its owner can read it until it's
    shared with storage.share()."""
    handle, name = tempfile.mkstemp(prefix=".arms-backup-", dir=folder)
    os.close(handle)
    temp = Path(name)
    try:
        source = sqlite3.connect(db_path)
        try:
            target = sqlite3.connect(temp)
            try:
                source.backup(target)
                result = target.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                target.close()
        finally:
            source.close()
        if result != "ok":
            raise BackupError("The copy failed its integrity check - the database may be damaged.")
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return temp


def auto_backup(db_path: Path) -> Path | None:
    """Make today's automatic backup unless there already is one, then delete
    the oldest automatic ones. Returns the new file, or None if not needed."""
    try:
        if not db_path.is_file() or db_path.stat().st_size == 0:
            return None  # first run: nothing to back up yet
        folder = backup_dir(db_path)
        target = folder / f"arms-auto-{datetime.now():%Y-%m-%d}.db"
        if target.exists():
            return None
        make_backup_dir(db_path)
        os.replace(copy_database(db_path, folder), target)
        storage.share(target)
        automatic = sorted(p for p in folder.iterdir() if is_automatic(p))  # by date
        for old in automatic[:-AUTO_KEEP]:
            old.unlink(missing_ok=True)
        return target
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(_message(exc)) from None


def manual_backup(db_path: Path, folder: Path) -> Path:
    """Copy the database into folder under a new, dated name."""
    try:
        if folder == backup_dir(db_path):
            make_backup_dir(db_path)
        elif not folder.is_dir():
            # Not created: it's probably a USB drive that isn't mounted, and the
            # backup would silently land on this computer's own disk instead.
            raise BackupError("That folder doesn't exist. If it's a USB drive, is it mounted?")
        temp = copy_database(db_path, folder)
        try:
            stem = f"arms-{datetime.now():%Y-%m-%d-%H%M%S}"
            target = folder / f"{stem}.db"
            number = 2
            while True:
                try:
                    target.open("xb").close()  # claim the name; never overwrite a backup
                    break
                except FileExistsError:
                    target = folder / f"{stem}-{number}.db"
                    number += 1
            os.replace(temp, target)
            storage.share(target)
        finally:
            temp.unlink(missing_ok=True)  # already renamed, unless that failed
        return target
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(_message(exc)) from None


def _message(exc: Exception) -> str:
    return f"Could not back up: {getattr(exc, 'strerror', None) or exc}"
