"""SQLite data access layer for ARMS."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from arms import storage

DEFAULT_DB_PATH = storage.DATA_DIR / "arms.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS personnel (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    rank TEXT,
    section TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS weapons (
    id INTEGER PRIMARY KEY,
    stock_number TEXT NOT NULL,
    serial_number TEXT NOT NULL UNIQUE,
    nomenclature TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'in_arms_room',
    notes TEXT,
    assigned_personnel_id INTEGER REFERENCES personnel(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Weapons cards (DA 3749) that are out. Turning one in deletes its row.
CREATE TABLE IF NOT EXISTS weapon_cards (
    weapon_id INTEGER NOT NULL REFERENCES weapons(id),
    personnel_id INTEGER NOT NULL REFERENCES personnel(id),
    issued_at TEXT NOT NULL,
    PRIMARY KEY (personnel_id, weapon_id)
);

CREATE TABLE IF NOT EXISTS optics (
    id INTEGER PRIMARY KEY,
    serial_number TEXT NOT NULL UNIQUE,
    optic_type TEXT NOT NULL,
    assigned_item_id INTEGER REFERENCES weapons(id),
    notes TEXT,
    former_serials TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS signouts (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES weapons(id),
    personnel_id INTEGER NOT NULL REFERENCES personnel(id),
    signed_out_by INTEGER NOT NULL REFERENCES users(id),
    signed_out_at TEXT NOT NULL DEFAULT (datetime('now')),
    expected_return_at TEXT,
    signed_in_at TEXT,
    signed_in_by INTEGER REFERENCES users(id),
    condition_out TEXT,
    condition_in TEXT,
    notes TEXT,
    notes_in TEXT,
    optics TEXT
);

CREATE TABLE IF NOT EXISTS service_records (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES weapons(id),
    opened_at TEXT NOT NULL DEFAULT (datetime('now')),
    closed_at TEXT,
    logged_by INTEGER NOT NULL REFERENCES users(id),
    closed_by INTEGER REFERENCES users(id),
    performed_by TEXT,
    description TEXT NOT NULL,
    resolution TEXT,
    status TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS material_numbers (
    item_type TEXT PRIMARY KEY,
    material_number TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS receipt_items (
    id INTEGER PRIMARY KEY,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit TEXT NOT NULL,
    material_number TEXT NOT NULL,
    included INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS inventory_items (
    id INTEGER PRIMARY KEY,
    stock_number TEXT NOT NULL,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    position INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Encrypted, see compliance.py.
CREATE TABLE IF NOT EXISTS compliance_marks (
    item TEXT PRIMARY KEY,
    data BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signouts_item ON signouts(item_id);
CREATE INDEX IF NOT EXISTS idx_signouts_open ON signouts(item_id, signed_in_at);
CREATE INDEX IF NOT EXISTS idx_service_item ON service_records(item_id);
CREATE INDEX IF NOT EXISTS idx_optics_assigned ON optics(assigned_item_id);
"""


def now_str() -> str:
    """Local-time date (no time-of-day - sign-out/sign-in/maintenance events
    only track which day they happened) used for both manually back-dated
    entries and default pre-filled values, so the two stay consistent."""
    return datetime.now().strftime("%Y-%m-%d")


def parse_date(text: str) -> str | None:
    """A typed date as YYYY-MM-DD, or None if it isn't one."""
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def is_overdue(expected_return_at: str | None) -> bool:
    """Whether an open sign-out's return date has passed; due today is not
    overdue. Sign-outs from before that field was checked may hold any text
    ("Friday"), which is never overdue."""
    due = parse_date(expected_return_at or "")
    return due is not None and due < now_str()


def _migrate_legacy_schema(conn: sqlite3.Connection) -> None:
    """Upgrade pre-rename databases in place: borrowers->personnel (unit->section),
    checkouts->signouts (borrower_id->personnel_id, checked_*->signed_*),
    items->weapons (category dropped)."""
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    if "borrowers" in tables and "personnel" not in tables:
        conn.execute("ALTER TABLE borrowers RENAME TO personnel")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(personnel)")}
        if "unit" in columns:
            conn.execute("ALTER TABLE personnel RENAME COLUMN unit TO section")

    if "items" in tables and "weapons" not in tables:
        conn.execute("ALTER TABLE items RENAME TO weapons")
        # category is no longer used (optics are tracked separately; everything
        # else is assumed to be a weapon) - left in place, unused, rather than
        # dropped, to avoid relying on SQLite's newer DROP COLUMN support.

    if "weapons" in tables or "items" in tables:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(weapons)")}
        if "stock_number" not in columns:
            # No sensible value to backfill with, so migrated rows just get ''
            # until the armorer fills it in via Edit.
            conn.execute("ALTER TABLE weapons ADD COLUMN stock_number TEXT NOT NULL DEFAULT ''")
        if "assigned_personnel_id" not in columns:
            # Nullable, no backfill needed - migrated rows just start unassigned.
            conn.execute("ALTER TABLE weapons ADD COLUMN assigned_personnel_id INTEGER REFERENCES personnel(id)")

    if "users" in tables:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        if "active" not in columns:
            # Accounts are deactivated, never deleted (audit trail) - every
            # pre-existing account starts out active.
            conn.execute("ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
        if "is_admin" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
            # Before roles existed every account could manage accounts, so
            # someone has to inherit that or nobody could. The oldest account
            # is the one created on the bootstrap screen.
            conn.execute("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users)")

    if "checkouts" in tables and "signouts" not in tables:
        conn.execute("ALTER TABLE checkouts RENAME TO signouts")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(signouts)")}
        renames = {
            "borrower_id": "personnel_id",
            "checked_out_by": "signed_out_by",
            "checked_out_at": "signed_out_at",
            "checked_in_at": "signed_in_at",
            "checked_in_by": "signed_in_by",
        }
        for old, new in renames.items():
            if old in columns:
                conn.execute(f"ALTER TABLE signouts RENAME COLUMN {old} TO {new}")

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(signouts)")}
    if columns and "optics" not in columns:
        # Left NULL ("not recorded") on existing sign-outs: which optic is on
        # the weapon today doesn't say which one went out with it back then.
        conn.execute("ALTER TABLE signouts ADD COLUMN optics TEXT")

    if columns and "notes_in" not in columns:
        # Signing in used to overwrite the sign-out notes, so a closed
        # sign-out's notes are the ones from sign-in.
        conn.execute("ALTER TABLE signouts ADD COLUMN notes_in TEXT")
        conn.execute("UPDATE signouts SET notes_in = notes, notes = NULL WHERE signed_in_at IS NOT NULL")

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(optics)")}
    if columns and "former_serials" not in columns:
        conn.execute("ALTER TABLE optics ADD COLUMN former_serials TEXT NOT NULL DEFAULT '[]'")

    conn.commit()


def _move_weapon_cards(conn: sqlite3.Connection) -> None:
    """In 1.10.0, a card was recorded on its weapon, so only one could be out.
    Needs the new table, so this runs after SCHEMA. The old columns stay, but
    have to be empty: they reference personnel, and would block merging."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(weapons)")}
    if "card_personnel_id" not in columns:
        return
    with conn:
        conn.execute(
            """INSERT OR IGNORE INTO weapon_cards (weapon_id, personnel_id, issued_at)
               SELECT id, card_personnel_id, COALESCE(card_issued_at, '') FROM weapons
               WHERE card_personnel_id IS NOT NULL"""
        )
        conn.execute(
            """UPDATE weapons SET card_personnel_id = NULL, card_issued_at = NULL
               WHERE card_personnel_id IS NOT NULL"""
        )


def connect(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if not db_path.exists():
        # SQLite would make it read-only for the group. Its journal files copy
        # the database's permissions.
        db_path.touch()
        storage.share(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _migrate_legacy_schema(conn)
    conn.executescript(SCHEMA)
    _move_weapon_cards(conn)
    conn.commit()
    return conn


def has_any_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


# -- users ------------------------------------------------------------------

def create_user(conn, username: str, password_hash: str, password_salt: str, is_admin: bool = False) -> int:
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, password_salt, is_admin) VALUES (?, ?, ?, ?)",
        (username, password_hash, password_salt, 1 if is_admin else 0),
    )
    conn.commit()
    return cur.lastrowid


def get_user_by_username(conn, username: str):
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user(conn, user_id: int):
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users(conn):
    return conn.execute(
        "SELECT id, username, is_admin, active, created_at FROM users ORDER BY username"
    ).fetchall()


def set_user_password(conn, user_id: int, password_hash: str, password_salt: str) -> None:
    conn.execute(
        "UPDATE users SET password_hash = ?, password_salt = ? WHERE id = ?",
        (password_hash, password_salt, user_id),
    )
    conn.commit()


def set_user_active(conn, user_id: int, active: bool) -> None:
    """Deactivate/reactivate an account. There is deliberately no delete_user:
    users rows are referenced by signouts/service_records for auditing."""
    conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
    conn.commit()


def set_user_admin(conn, user_id: int, is_admin: bool) -> None:
    conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (1 if is_admin else 0, user_id))
    conn.commit()


# -- personnel ---------------------------------------------------------------

def create_personnel(conn, full_name: str, rank: str = "", section: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO personnel (full_name, rank, section) VALUES (?, ?, ?)",
        (full_name, rank, section),
    )
    conn.commit()
    return cur.lastrowid


def list_personnel(conn, active_only: bool = True):
    if active_only:
        return conn.execute(
            "SELECT * FROM personnel WHERE active = 1 ORDER BY full_name"
        ).fetchall()
    return conn.execute("SELECT * FROM personnel ORDER BY full_name").fetchall()


def get_personnel(conn, personnel_id: int):
    return conn.execute("SELECT * FROM personnel WHERE id = ?", (personnel_id,)).fetchone()


def set_personnel_active(conn, personnel_id: int, active: bool) -> int:
    """Deactivating someone also unassigns their weapons on the MAL.
    Returns how many were unassigned. Raises OutdatedError if they still have
    a weapons card, which has to be turned in first."""
    with conn:
        if active:
            conn.execute("UPDATE personnel SET active = 1 WHERE id = ?", (personnel_id,))
            return 0
        cur = conn.execute(
            """UPDATE personnel SET active = 0 WHERE id = :person
               AND NOT EXISTS (SELECT 1 FROM weapon_cards WHERE personnel_id = :person)""",
            {"person": personnel_id},
        )
        if cur.rowcount == 0:
            raise OutdatedError
        return conn.execute(
            "UPDATE weapons SET assigned_personnel_id = NULL WHERE assigned_personnel_id = ?",
            (personnel_id,),
        ).rowcount


def update_personnel(conn, personnel_id: int, full_name: str, rank: str, section: str) -> None:
    conn.execute(
        "UPDATE personnel SET full_name = ?, rank = ?, section = ? WHERE id = ?",
        (full_name, rank, section, personnel_id),
    )
    conn.commit()


def personnel_usage(conn, personnel_id: int) -> tuple[int, int]:
    """(sign-out rows, MAL-assigned weapons) referencing this person."""
    signouts = conn.execute(
        "SELECT COUNT(*) FROM signouts WHERE personnel_id = ?", (personnel_id,)
    ).fetchone()[0]
    mal = conn.execute(
        "SELECT COUNT(*) FROM weapons WHERE assigned_personnel_id = ?", (personnel_id,)
    ).fetchone()[0]
    return signouts, mal


def count_weapon_cards(conn, personnel_id: int) -> int:
    """How many weapons cards this person has."""
    return conn.execute(
        "SELECT COUNT(*) FROM weapon_cards WHERE personnel_id = ?", (personnel_id,)
    ).fetchone()[0]


def merge_personnel(conn, from_id: int, into_id: int) -> None:
    """Fold duplicate personnel record from_id into into_id: repoint every
    sign-out, MAL assignment and weapons card, fill any blank rank/section on
    into_id from from_id, then delete from_id. If both have a card for the same
    weapon, into_id's is kept. One transaction - all or nothing. These
    are the only three references to personnel; if another table ever gains a
    personnel_id column, repoint it here too."""
    if from_id == into_id:
        raise ValueError("Cannot merge a person into themselves.")
    with conn:
        conn.execute("UPDATE signouts SET personnel_id = ? WHERE personnel_id = ?", (into_id, from_id))
        conn.execute(
            "UPDATE weapons SET assigned_personnel_id = ? WHERE assigned_personnel_id = ?",
            (into_id, from_id),
        )
        conn.execute(
            "UPDATE OR IGNORE weapon_cards SET personnel_id = ? WHERE personnel_id = ?", (into_id, from_id)
        )
        conn.execute("DELETE FROM weapon_cards WHERE personnel_id = ?", (from_id,))
        conn.execute(
            """UPDATE personnel SET
                   rank = CASE WHEN COALESCE(rank, '') = '' THEN
                       (SELECT COALESCE(rank, '') FROM personnel WHERE id = :src) ELSE rank END,
                   section = CASE WHEN COALESCE(section, '') = '' THEN
                       (SELECT COALESCE(section, '') FROM personnel WHERE id = :src) ELSE section END
               WHERE id = :dst""",
            {"src": from_id, "dst": into_id},
        )
        conn.execute("DELETE FROM personnel WHERE id = ?", (from_id,))


# -- weapons --------------------------------------------------------------------

def create_weapon(conn, stock_number: str, serial_number: str, nomenclature: str, notes: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO weapons (stock_number, serial_number, nomenclature, notes) VALUES (?, ?, ?, ?)",
        (stock_number, serial_number, nomenclature, notes),
    )
    conn.commit()
    return cur.lastrowid


def list_weapons(conn, status: str | None = None):
    # stock_number, serial_number is the default shown in the UI - blank
    # stock numbers (e.g. from a migrated row) sort first and fall back to
    # serial_number since '' compares lowest. The Weapons/Sign Out/
    # Maintenance screens let the armorer re-sort by any column via a header
    # click (see arms/sortable.py); this is only the order a fresh load starts in.
    if status:
        return conn.execute(
            "SELECT * FROM weapons WHERE status = ? ORDER BY stock_number, serial_number", (status,)
        ).fetchall()
    return conn.execute("SELECT * FROM weapons ORDER BY stock_number, serial_number").fetchall()


def get_weapon(conn, weapon_id: int):
    return conn.execute("SELECT * FROM weapons WHERE id = ?", (weapon_id,)).fetchone()


def get_weapon_by_serial(conn, serial_number: str):
    return conn.execute("SELECT * FROM weapons WHERE serial_number = ?", (serial_number,)).fetchone()


class OutdatedError(Exception):
    """The record was changed meanwhile, such as by ARMS on another account, so
    nothing was done: what the screen shows is no longer true."""


def _take_from_arms_room(conn, weapon_id: int, status: str) -> None:
    """Check and change in one statement, so two sessions can't both succeed.
    The caller adds the history row and commits."""
    cur = conn.execute(
        "UPDATE weapons SET status = ? WHERE id = ? AND status = 'in_arms_room'", (status, weapon_id)
    )
    if cur.rowcount == 0:
        conn.rollback()
        raise OutdatedError


def set_weapon_status(conn, weapon_id: int, status: str) -> None:
    conn.execute("UPDATE weapons SET status = ? WHERE id = ?", (status, weapon_id))
    conn.commit()


def update_weapon(
    conn, weapon_id: int, stock_number: str, serial_number: str, nomenclature: str, notes: str
) -> None:
    conn.execute(
        "UPDATE weapons SET stock_number = ?, serial_number = ?, nomenclature = ?, notes = ? WHERE id = ?",
        (stock_number, serial_number, nomenclature, notes, weapon_id),
    )
    conn.commit()


def assign_personnel(conn, weapon_id: int, personnel_id: int) -> None:
    conn.execute("UPDATE weapons SET assigned_personnel_id = ? WHERE id = ?", (personnel_id, weapon_id))
    conn.commit()


def unassign_personnel(conn, weapon_id: int) -> None:
    conn.execute("UPDATE weapons SET assigned_personnel_id = NULL WHERE id = ?", (weapon_id,))
    conn.commit()


def issue_weapon_card(conn, weapon_id: int, personnel_id: int, issued_at: str) -> None:
    """Record that personnel_id was given a card for the weapon. Others can
    have one for it too. Raises OutdatedError if they already have it, are
    inactive, or if the person or weapon no longer exists."""
    try:
        with conn:
            cur = conn.execute(
                """INSERT INTO weapon_cards (weapon_id, personnel_id, issued_at)
                   SELECT ?, id, ? FROM personnel WHERE id = ? AND active = 1""",
                (weapon_id, issued_at, personnel_id),
            )
            if cur.rowcount == 0:
                raise OutdatedError
    except sqlite3.IntegrityError:
        raise OutdatedError from None


def turn_in_weapon_card(conn, weapon_id: int, personnel_id: int) -> None:
    """Record that personnel_id gave their card for the weapon back. Raises
    OutdatedError if they no longer have it."""
    with conn:
        cur = conn.execute(
            "DELETE FROM weapon_cards WHERE weapon_id = ? AND personnel_id = ?", (weapon_id, personnel_id)
        )
        if cur.rowcount == 0:
            raise OutdatedError


def list_weapon_cards(conn):
    """Every weapons card that's out, with its weapon and who has it."""
    return conn.execute(
        """SELECT c.*, w.stock_number, w.serial_number,
                  p.full_name AS personnel_name, p.rank AS personnel_rank, p.section AS personnel_section
           FROM weapon_cards c
           JOIN weapons w ON w.id = c.weapon_id
           JOIN personnel p ON p.id = c.personnel_id
           ORDER BY w.stock_number, w.serial_number, c.issued_at, p.full_name"""
    ).fetchall()


def weapon_has_cards(conn, weapon_id: int) -> bool:
    return (
        conn.execute("SELECT 1 FROM weapon_cards WHERE weapon_id = ? LIMIT 1", (weapon_id,)).fetchone()
        is not None
    )


def lacks_weapon_card(conn, weapon_id: int, personnel_id: int | None) -> bool:
    """Whether to warn that someone (None: not in ARMS yet) has no card for a
    weapon. Never if no cards are recorded at all: then they aren't tracked here."""
    row = conn.execute(
        "SELECT COUNT(*) AS cards, SUM(weapon_id = ? AND personnel_id = ?) AS theirs FROM weapon_cards",
        (weapon_id, personnel_id),
    ).fetchone()
    return bool(row["cards"]) and not row["theirs"]


def list_weapons_with_mal(conn):
    """Every weapon, with who it's assigned to."""
    return conn.execute(
        """SELECT w.*, p.full_name AS personnel_name, p.rank AS personnel_rank, p.section AS personnel_section
           FROM weapons w
           LEFT JOIN personnel p ON p.id = w.assigned_personnel_id
           ORDER BY w.stock_number, w.serial_number"""
    ).fetchall()


def list_weapons_with_last_activity(conn, status: str | None = None):
    """Like list_weapons(), plus two dates (NULL if it never happened):
    last_service_at, the opened_at of the weapon's most recent service
    record, and last_signout_at, the signed_out_at of its most recent
    sign-out. MAX() over the text columns is chronological because both are
    ISO-formatted, including legacy rows that still carry a time."""
    where = "WHERE w.status = ?" if status else ""
    params = (status,) if status else ()
    return conn.execute(
        f"""SELECT w.*,
                   (SELECT MAX(s.opened_at) FROM service_records s
                    WHERE s.item_id = w.id) AS last_service_at,
                   (SELECT MAX(o.signed_out_at) FROM signouts o
                    WHERE o.item_id = w.id) AS last_signout_at
            FROM weapons w
            {where}
            ORDER BY w.stock_number, w.serial_number""",
        params,
    ).fetchall()


def weapon_has_history(conn, weapon_id: int) -> bool:
    return (
        conn.execute("SELECT 1 FROM signouts WHERE item_id = ? LIMIT 1", (weapon_id,)).fetchone()
        is not None
        or conn.execute(
            "SELECT 1 FROM service_records WHERE item_id = ? LIMIT 1", (weapon_id,)
        ).fetchone()
        is not None
    )


def delete_weapon(conn, weapon_id: int) -> None:
    conn.execute("UPDATE optics SET assigned_item_id = NULL WHERE assigned_item_id = ?", (weapon_id,))
    conn.execute("DELETE FROM weapons WHERE id = ?", (weapon_id,))
    conn.commit()


# -- optics ---------------------------------------------------------------------

def create_optic(conn, serial_number: str, optic_type: str, notes: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO optics (serial_number, optic_type, notes) VALUES (?, ?, ?)",
        (serial_number, optic_type, notes),
    )
    conn.commit()
    return cur.lastrowid


def get_optic_by_serial(conn, serial_number: str):
    return conn.execute("SELECT * FROM optics WHERE serial_number = ?", (serial_number,)).fetchone()


def get_optic(conn, optic_id: int):
    return conn.execute("SELECT * FROM optics WHERE id = ?", (optic_id,)).fetchone()


def list_optics(conn):
    return conn.execute(
        """SELECT o.*, w.serial_number AS item_serial, w.nomenclature AS item_nomenclature
           FROM optics o
           LEFT JOIN weapons w ON w.id = o.assigned_item_id
           ORDER BY o.optic_type, o.serial_number"""
    ).fetchall()


def get_optics_for_item(conn, weapon_id: int):
    return conn.execute(
        "SELECT * FROM optics WHERE assigned_item_id = ? ORDER BY optic_type, serial_number", (weapon_id,)
    ).fetchall()


def assign_optic(conn, optic_id: int, weapon_id: int) -> None:
    conn.execute("UPDATE optics SET assigned_item_id = ? WHERE id = ?", (weapon_id, optic_id))
    conn.commit()


def unassign_optic(conn, optic_id: int) -> None:
    conn.execute("UPDATE optics SET assigned_item_id = NULL WHERE id = ?", (optic_id,))
    conn.commit()


def update_optic(conn, optic_id: int, serial_number: str, optic_type: str, notes: str) -> None:
    """Remembers the old serial if it changes, since past sign-outs still
    have the optic under that one (see optic_history)."""
    optic = get_optic(conn, optic_id)
    former = json.loads(optic["former_serials"])
    if serial_number != optic["serial_number"] and optic["serial_number"] not in former:
        former.append(optic["serial_number"])
    conn.execute(
        "UPDATE optics SET serial_number = ?, optic_type = ?, notes = ?, former_serials = ? WHERE id = ?",
        (serial_number, optic_type, notes, json.dumps(former), optic_id),
    )
    conn.commit()


def delete_optic(conn, optic_id: int) -> None:
    # Optics have no history tables referencing them (signouts/service_records
    # point at weapons only), so unlike delete_weapon there's nothing to check.
    conn.execute("DELETE FROM optics WHERE id = ?", (optic_id,))
    conn.commit()


# -- signouts ------------------------------------------------------------------

def open_signout(
    conn, item_id: int, personnel_id: int, signed_out_by: int, signed_out_at: str,
    expected_return_at: str | None, condition_out: str, notes: str,
) -> int:
    """Also records the optics assigned to the weapon right now, as a copy of
    their type and serial, so that reassigning, editing or deleting an optic
    later doesn't change what the sign-out says went out. Raises OutdatedError
    if the weapon isn't in the arms room."""
    _take_from_arms_room(conn, item_id, "signed_out")
    optics = json.dumps(
        [[o["optic_type"], o["serial_number"]] for o in get_optics_for_item(conn, item_id)]
    )
    cur = conn.execute(
        """INSERT INTO signouts
           (item_id, personnel_id, signed_out_by, signed_out_at, expected_return_at, condition_out, notes, optics)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (item_id, personnel_id, signed_out_by, signed_out_at, expected_return_at, condition_out, notes, optics),
    )
    conn.commit()
    return cur.lastrowid


def describe_signout_optics(optics: str | None) -> str:
    """A sign-out's `optics` as text: "" if it went out without one, or "not
    recorded" for sign-outs from before ARMS kept track."""
    if optics is None:
        return "not recorded"
    return ", ".join(f"{optic_type} {serial}" for optic_type, serial in json.loads(optics))


def get_signout(conn, signout_id: int):
    return conn.execute("SELECT * FROM signouts WHERE id = ?", (signout_id,)).fetchone()


def get_open_signout_for_item(conn, item_id: int):
    return conn.execute(
        "SELECT * FROM signouts WHERE item_id = ? AND signed_in_at IS NULL", (item_id,)
    ).fetchone()


def list_open_signouts(conn):
    return conn.execute(
        """SELECT s.*, w.stock_number, w.serial_number, w.nomenclature,
                  p.full_name AS personnel_name, p.rank AS personnel_rank, p.section AS personnel_section
           FROM signouts s
           JOIN weapons w ON w.id = s.item_id
           JOIN personnel p ON p.id = s.personnel_id
           WHERE s.signed_in_at IS NULL
           ORDER BY w.stock_number, w.serial_number"""
    ).fetchall()


def count_overdue_signouts(conn) -> int:
    rows = conn.execute("SELECT expected_return_at FROM signouts WHERE signed_in_at IS NULL")
    return sum(is_overdue(row["expected_return_at"]) for row in rows)


def close_signout(
    conn, signout_id: int, signed_in_by: int, signed_in_at: str,
    condition_in: str, notes_in: str,
) -> int:
    """Always returns the weapon to in_arms_room and returns its item_id -
    sending it onward to maintenance is a separate, explicit step (see
    open_service_record), not something this function decides on its own.
    Raises OutdatedError if it was already signed in."""
    row = conn.execute("SELECT item_id FROM signouts WHERE id = ?", (signout_id,)).fetchone()
    cur = conn.execute(
        """UPDATE signouts
           SET signed_in_at = ?, signed_in_by = ?, condition_in = ?, notes_in = ?
           WHERE id = ? AND signed_in_at IS NULL""",
        (signed_in_at, signed_in_by, condition_in, notes_in, signout_id),
    )
    if cur.rowcount == 0:
        conn.rollback()
        raise OutdatedError
    set_weapon_status(conn, row["item_id"], "in_arms_room")
    conn.commit()
    return row["item_id"]


def item_history(conn, item_id: int):
    signouts = conn.execute(
        """SELECT s.*, p.full_name AS personnel_name, p.rank AS personnel_rank, p.section AS personnel_section,
                  u1.username AS signed_out_by_name, u2.username AS signed_in_by_name
           FROM signouts s
           JOIN personnel p ON p.id = s.personnel_id
           JOIN users u1 ON u1.id = s.signed_out_by
           LEFT JOIN users u2 ON u2.id = s.signed_in_by
           WHERE s.item_id = ?
           ORDER BY s.signed_out_at DESC""",
        (item_id,),
    ).fetchall()
    services = conn.execute(
        """SELECT s.*, u1.username AS logged_by_name, u2.username AS closed_by_name
           FROM service_records s
           JOIN users u1 ON u1.id = s.logged_by
           LEFT JOIN users u2 ON u2.id = s.closed_by
           WHERE s.item_id = ?
           ORDER BY s.opened_at DESC""",
        (item_id,),
    ).fetchall()
    return signouts, services


def optic_history(conn, optic_id: int):
    """Every sign-out that recorded this optic, newest first, matched by its
    serial now or any it had before. A former serial that another optic has
    now counts as that other optic's."""
    optic = get_optic(conn, optic_id)
    serials = {optic["serial_number"]}
    serials.update(s for s in json.loads(optic["former_serials"]) if get_optic_by_serial(conn, s) is None)
    rows = conn.execute(
        """SELECT s.*, w.stock_number, w.serial_number, w.nomenclature,
                  p.full_name AS personnel_name, p.rank AS personnel_rank, p.section AS personnel_section,
                  u1.username AS signed_out_by_name, u2.username AS signed_in_by_name
           FROM signouts s
           JOIN weapons w ON w.id = s.item_id
           JOIN personnel p ON p.id = s.personnel_id
           JOIN users u1 ON u1.id = s.signed_out_by
           LEFT JOIN users u2 ON u2.id = s.signed_in_by
           WHERE s.optics IS NOT NULL
           ORDER BY s.signed_out_at DESC, s.id DESC"""
    )
    return [row for row in rows if any(serial in serials for _, serial in json.loads(row["optics"]))]


def count_signouts_without_optic_record(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM signouts WHERE optics IS NULL").fetchone()[0]


# -- service records -------------------------------------------------------------

def open_service_record(
    conn, item_id: int, logged_by: int, opened_at: str, description: str, performed_by: str
) -> int:
    """Raises OutdatedError if the weapon isn't in the arms room."""
    _take_from_arms_room(conn, item_id, "in_maintenance")
    cur = conn.execute(
        """INSERT INTO service_records (item_id, logged_by, opened_at, description, performed_by)
           VALUES (?, ?, ?, ?, ?)""",
        (item_id, logged_by, opened_at, description, performed_by),
    )
    conn.commit()
    return cur.lastrowid


def list_open_service_records(conn):
    return conn.execute(
        """SELECT s.*, w.stock_number, w.serial_number, w.nomenclature
           FROM service_records s
           JOIN weapons w ON w.id = s.item_id
           WHERE s.status = 'open'
           ORDER BY w.stock_number, w.serial_number"""
    ).fetchall()


def close_service_record(conn, record_id: int, closed_by: int, closed_at: str, resolution: str) -> None:
    """Raises OutdatedError if it was already closed."""
    row = conn.execute("SELECT item_id FROM service_records WHERE id = ?", (record_id,)).fetchone()
    cur = conn.execute(
        """UPDATE service_records
           SET status = 'closed', closed_at = ?, closed_by = ?, resolution = ?
           WHERE id = ? AND status = 'open'""",
        (closed_at, closed_by, resolution, record_id),
    )
    if cur.rowcount == 0:
        conn.rollback()
        raise OutdatedError
    set_weapon_status(conn, row["item_id"], "in_arms_room")
    conn.commit()


# -- hand receipts ---------------------------------------------------------------

def item_type_key(name: str) -> str:
    """How material_numbers identifies a weapon nomenclature or optic type:
    ignoring case and spacing, like the printed MAL's grouping."""
    return " ".join(name.split()).casefold()


def list_item_types(conn) -> list[str]:
    """Every weapon nomenclature and optic type in use, once each."""
    rows = conn.execute("SELECT nomenclature AS name FROM weapons UNION SELECT optic_type FROM optics")
    types = {}
    for row in rows:
        types.setdefault(item_type_key(row["name"]), " ".join(row["name"].split()))
    return [types[key] for key in sorted(types)]


def list_item_counts(conn) -> list[tuple[str, str, int]]:
    """(name, material number, how many ARMS has) for each type of weapon,
    then for each type of optic. Signed-out ones count too."""
    numbers = get_material_numbers(conn)
    counts = []
    for query in ("SELECT nomenclature AS name FROM weapons", "SELECT optic_type AS name FROM optics"):
        types: dict[str, list] = {}
        for row in conn.execute(query + " ORDER BY id"):
            key = item_type_key(row["name"])
            types.setdefault(key, [" ".join(row["name"].split()), 0])[1] += 1
        counts += [(types[key][0], numbers.get(key, ""), types[key][1]) for key in sorted(types)]
    return counts


def get_material_numbers(conn) -> dict[str, str]:
    """Material numbers (NSNs) by item_type_key()."""
    rows = conn.execute("SELECT item_type, material_number FROM material_numbers")
    return {row["item_type"]: row["material_number"] for row in rows}


def set_material_number(conn, name: str, material_number: str) -> None:
    key = item_type_key(name)
    conn.execute("DELETE FROM material_numbers WHERE item_type = ?", (key,))
    if material_number:
        conn.execute("INSERT INTO material_numbers VALUES (?, ?)", (key, material_number))
    conn.commit()


def list_receipt_items(conn):
    """The additional items (sling, magazines...) that hand receipts can list
    below the weapon. `included` is whether new ones do."""
    return conn.execute("SELECT * FROM receipt_items ORDER BY id").fetchall()


def save_receipt_item(
    conn, item_id: int | None, description: str, quantity: int, unit: str, material_number: str
) -> int:
    """Change an additional item, or add one if item_id is None."""
    values = (description, quantity, unit, material_number)
    if item_id is None:
        item_id = conn.execute(
            "INSERT INTO receipt_items (description, quantity, unit, material_number) VALUES (?, ?, ?, ?)",
            values,
        ).lastrowid
    else:
        conn.execute(
            """UPDATE receipt_items SET description = ?, quantity = ?, unit = ?, material_number = ?
               WHERE id = ?""",
            (*values, item_id),
        )
    conn.commit()
    return item_id


def delete_receipt_item(conn, item_id: int) -> None:
    conn.execute("DELETE FROM receipt_items WHERE id = ?", (item_id,))
    conn.commit()


def set_included_receipt_items(conn, item_ids: set[int]) -> None:
    conn.execute("UPDATE receipt_items SET included = 0")
    conn.executemany("UPDATE receipt_items SET included = 1 WHERE id = ?", [(i,) for i in item_ids])
    conn.commit()


def list_inventory_items(conn):
    """What the opening and closing inventories list, in the order they
    print it. Separate from weapons and optics; stock_number here is an NSN."""
    return conn.execute("SELECT * FROM inventory_items ORDER BY position, id").fetchall()


def save_inventory_item(
    conn, item_id: int | None, stock_number: str, description: str, quantity: int
) -> None:
    """Change an inventory item, or add one at the end if item_id is None."""
    values = (stock_number, description, quantity)
    if item_id is None:
        conn.execute(
            """INSERT INTO inventory_items (stock_number, description, quantity, position)
               VALUES (?, ?, ?, (SELECT COALESCE(MAX(position), 0) + 1 FROM inventory_items))""",
            values,
        )
    else:
        conn.execute(
            "UPDATE inventory_items SET stock_number = ?, description = ?, quantity = ? WHERE id = ?",
            (*values, item_id),
        )
    conn.commit()


def move_inventory_item(conn, item_id: int, step: int) -> None:
    """One place up (step -1) or down (1). Does nothing at either end."""
    ids = [row["id"] for row in list_inventory_items(conn)]
    if item_id not in ids:
        return  # removed meanwhile
    old = ids.index(item_id)
    new = old + step
    if not 0 <= new < len(ids):
        return
    ids[old], ids[new] = ids[new], ids[old]
    conn.executemany(
        "UPDATE inventory_items SET position = ? WHERE id = ?",
        [(position, i) for position, i in enumerate(ids, start=1)],
    )
    conn.commit()


def delete_inventory_item(conn, item_id: int) -> None:
    conn.execute("DELETE FROM inventory_items WHERE id = ?", (item_id,))
    conn.commit()


def get_setting(conn, name: str, default: str = "") -> str:
    """default is for a setting never saved, not one saved blank."""
    row = conn.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return row["value"] if row else default


IDLE_MINUTES = 15


def get_idle_minutes(conn) -> int:
    """After how many minutes without use ARMS logs out. 0 means never."""
    value = get_setting(conn, "idle_logout_minutes")
    return int(value) if value.isdecimal() else IDLE_MINUTES


def set_idle_minutes(conn, minutes: int) -> None:
    set_setting(conn, "idle_logout_minutes", str(minutes))


def ids_test_due(conn, user_id: int) -> bool:
    """Whether to remind this armorer of this month's IDS (alarm system) test."""
    today = now_str()
    return (
        get_setting(conn, "ids_test_dismissed") != today[:7]
        and get_setting(conn, f"ids_test_snoozed_{user_id}") != today
    )


def snooze_ids_test(conn, user_id: int, date: str) -> None:
    """No more reminders on that date, for this armorer only."""
    set_setting(conn, f"ids_test_snoozed_{user_id}", date)


def dismiss_ids_test(conn, date: str) -> None:
    """No more reminders in that date's month, for anyone."""
    set_setting(conn, "ids_test_dismissed", date[:7])


def set_setting(conn, name: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, value))
    conn.commit()


def list_compliance_marks(conn) -> dict[str, bytes]:
    return {row["item"]: row["data"] for row in conn.execute("SELECT item, data FROM compliance_marks")}


def set_compliance_mark(conn, item: str, data: bytes) -> None:
    conn.execute("INSERT OR REPLACE INTO compliance_marks VALUES (?, ?)", (item, data))
    conn.commit()


def delete_compliance_mark(conn, item: str) -> None:
    conn.execute("DELETE FROM compliance_marks WHERE item = ?", (item,))
    conn.commit()


def replace_compliance_marks(conn, marks: dict[str, bytes]) -> None:
    with conn:
        conn.execute("DELETE FROM compliance_marks")
        conn.executemany("INSERT INTO compliance_marks VALUES (?, ?)", marks.items())
