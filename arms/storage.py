"""Where ARMS keeps its files: one folder shared by every account that uses it.

/opt/arms belongs to the `arms` group and is closed to everyone else, since
the database holds the roster and password hashes. Packages create it with
`arms-dedicated data-folder`. Up to 0.15.3 each account had its own files under
its home folder, which prepare() and move_banner() bring over.
"""

from __future__ import annotations

import getpass
import grp
import os
import shutil
import stat
from pathlib import Path

DATA_DIR = Path("/opt/arms")
GROUP = "arms"


class StorageError(Exception):
    """The data folder can't be used; the message is fit to show to the user."""


def is_shared(folder: Path) -> bool:
    """Whether files in folder should be writable by its group. The setgid bit
    marks such a folder, as it makes new files belong to the folder's group."""
    try:
        mode = folder.stat().st_mode
    except OSError:
        return False
    return bool(mode & stat.S_ISGID and mode & stat.S_IWGRP)


def share(path: Path) -> None:
    """Let the group use a file or folder just made in a shared folder. Other
    folders' permissions are the user's own business, so they're left alone."""
    if is_shared(path.parent):
        path.chmod(0o2770 if path.is_dir() else 0o660)


def legacy_db_path() -> Path:
    return Path.home() / ".local" / "share" / "arms" / "arms.db"


def legacy_banner_path() -> Path:
    return Path.home() / ".config" / "arms" / "banner.txt"


def prepare(folder: Path = DATA_DIR) -> str | None:
    """Check that the data folder is usable, and move this account's database
    from its old place if the folder has none yet. Returns a message for the
    user if there's something to tell."""
    _check_access(folder)
    old, new = legacy_db_path(), folder / "arms.db"
    if not old.is_file() or old.stat().st_size == 0:
        return None
    if new.exists():
        return (
            f"This account also has an older database, which isn't being used: {old}\n"
            f"Everyone now shares {new}. Rename the old one to stop this message."
        )
    _move_database(old, new)
    return f"Your ARMS database is now in {folder}. The old one was kept as {old.name}.moved."


def move_banner(new: Path) -> None:
    """Bring over a custom banner from its old place, if there's none yet."""
    old = legacy_banner_path()
    try:
        if old.is_file() and not new.exists() and os.access(new.parent, os.W_OK):
            shutil.copyfile(old, new)
            share(new)
            old.unlink()
    except OSError:
        pass  # only decoration; not worth stopping for


def _check_access(folder: Path) -> None:
    if not folder.is_dir():
        raise StorageError(
            f"The folder for ARMS's data, {folder}, doesn't exist. Reinstall the ARMS package, or run:\n"
            f"  sudo arms-dedicated data-folder\n"
            f"(from the source code: sudo packaging/arms-dedicated data-folder)"
        )
    if os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        return
    user = getpass.getuser()
    try:
        member = user in grp.getgrnam(GROUP).gr_mem
    except KeyError:
        member = False
    if member:
        raise StorageError(f"{user} was only just allowed to use ARMS. Log out of Linux and back in first.")
    raise StorageError(
        f"{user} isn't allowed to use ARMS on this computer. An administrator can allow it with:\n"
        f"  sudo usermod -aG {GROUP} {user}\n"
        f"Then log out of Linux and back in."
    )


def _move_database(old: Path, new: Path) -> None:
    from arms import backup  # imports this module

    if _is_open(old):
        raise StorageError(
            f"ARMS's database is about to move to {new.parent}, but another copy of ARMS is still "
            "using the old one. Quit that one first, then start ARMS again."
        )
    try:
        temp = backup.copy_database(old, new.parent)
        try:
            share(temp)
            os.link(temp, new)  # unlike a rename, never replaces an existing file
        finally:
            temp.unlink(missing_ok=True)
        old.rename(old.with_name(old.name + ".moved"))
    except FileExistsError:
        raise StorageError("Someone else just set up ARMS's database. Start ARMS again.") from None
    except (OSError, backup.BackupError, backup.sqlite3.Error) as exc:
        raise StorageError(f"Could not move the database {old} to {new.parent}: {exc}") from None

    # The database is safe by now, so a problem here only leaves backups behind.
    try:
        target = backup.make_backup_dir(new)
        for path in backup.list_backups(backup.backup_dir(old)):
            if not (target / path.name).exists():
                shutil.copy2(path, target / path.name)
                share(target / path.name)
                path.unlink()
    except OSError:
        pass


def _is_open(path: Path) -> bool:
    """Whether one of this account's processes has the file open."""
    info = path.stat()
    for link in Path("/proc").glob("[0-9]*/fd/*"):
        try:
            other = link.stat()
        except OSError:
            continue  # another account's, or already closed
        if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
            return True
    return False
