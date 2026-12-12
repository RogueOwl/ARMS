"""SQLite data access layer for ARMS."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path.home() / ".local" / "share" / "arms" / "arms.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS borrowers (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    rank TEXT,
    unit TEXT,
    id_number TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    serial_number TEXT NOT NULL UNIQUE,
    nomenclature TEXT NOT NULL,
    category TEXT,
    status TEXT NOT NULL DEFAULT 'in_arms_room',
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS checkouts (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id),
    borrower_id INTEGER NOT NULL REFERENCES borrowers(id),
    checked_out_by INTEGER NOT NULL REFERENCES users(id),
    checked_out_at TEXT NOT NULL DEFAULT (datetime('now')),
    expected_return_at TEXT,
    checked_in_at TEXT,
    checked_in_by INTEGER REFERENCES users(id),
    condition_out TEXT,
    condition_in TEXT,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS service_records (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id),
    opened_at TEXT NOT NULL DEFAULT (datetime('now')),
    closed_at TEXT,
    logged_by INTEGER NOT NULL REFERENCES users(id),
    closed_by INTEGER REFERENCES users(id),
    performed_by TEXT,
    description TEXT NOT NULL,
    resolution TEXT,
    status TEXT NOT NULL DEFAULT 'open'
);

CREATE INDEX IF NOT EXISTS idx_checkouts_item ON checkouts(item_id);
CREATE INDEX IF NOT EXISTS idx_checkouts_open ON checkouts(item_id, checked_in_at);
CREATE INDEX IF NOT EXISTS idx_service_item ON service_records(item_id);
"""


def connect(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def has_any_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


# -- users ------------------------------------------------------------------

def create_user(conn, username: str, password_hash: str, password_salt: str) -> int:
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, password_salt) VALUES (?, ?, ?)",
        (username, password_hash, password_salt),
    )
    conn.commit()
    return cur.lastrowid


def get_user_by_username(conn, username: str):
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def list_users(conn):
    return conn.execute("SELECT id, username, created_at FROM users ORDER BY username").fetchall()


# -- borrowers ---------------------------------------------------------------

def create_borrower(conn, full_name: str, rank: str = "", unit: str = "", id_number: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO borrowers (full_name, rank, unit, id_number) VALUES (?, ?, ?, ?)",
        (full_name, rank, unit, id_number),
    )
    conn.commit()
    return cur.lastrowid


def list_borrowers(conn, active_only: bool = True):
    if active_only:
        return conn.execute(
            "SELECT * FROM borrowers WHERE active = 1 ORDER BY full_name"
        ).fetchall()
    return conn.execute("SELECT * FROM borrowers ORDER BY full_name").fetchall()


def set_borrower_active(conn, borrower_id: int, active: bool) -> None:
    conn.execute("UPDATE borrowers SET active = ? WHERE id = ?", (1 if active else 0, borrower_id))
    conn.commit()


# -- items --------------------------------------------------------------------

def create_item(conn, serial_number: str, nomenclature: str, category: str = "", notes: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO items (serial_number, nomenclature, category, notes) VALUES (?, ?, ?, ?)",
        (serial_number, nomenclature, category, notes),
    )
    conn.commit()
    return cur.lastrowid


def list_items(conn, status: str | None = None):
    if status:
        return conn.execute(
            "SELECT * FROM items WHERE status = ? ORDER BY nomenclature, serial_number", (status,)
        ).fetchall()
    return conn.execute("SELECT * FROM items ORDER BY nomenclature, serial_number").fetchall()


def get_item(conn, item_id: int):
    return conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def get_item_by_serial(conn, serial_number: str):
    return conn.execute("SELECT * FROM items WHERE serial_number = ?", (serial_number,)).fetchone()


def set_item_status(conn, item_id: int, status: str) -> None:
    conn.execute("UPDATE items SET status = ? WHERE id = ?", (status, item_id))
    conn.commit()


def update_item(conn, item_id: int, nomenclature: str, category: str, notes: str) -> None:
    conn.execute(
        "UPDATE items SET nomenclature = ?, category = ?, notes = ? WHERE id = ?",
        (nomenclature, category, notes, item_id),
    )
    conn.commit()


# -- checkouts ------------------------------------------------------------------

def open_checkout(
    conn, item_id: int, borrower_id: int, checked_out_by: int,
    expected_return_at: str | None, condition_out: str, notes: str,
) -> int:
    cur = conn.execute(
        """INSERT INTO checkouts
           (item_id, borrower_id, checked_out_by, expected_return_at, condition_out, notes)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (item_id, borrower_id, checked_out_by, expected_return_at, condition_out, notes),
    )
    set_item_status(conn, item_id, "signed_out")
    conn.commit()
    return cur.lastrowid


def get_open_checkout_for_item(conn, item_id: int):
    return conn.execute(
        "SELECT * FROM checkouts WHERE item_id = ? AND checked_in_at IS NULL", (item_id,)
    ).fetchone()


def list_open_checkouts(conn):
    return conn.execute(
        """SELECT c.*, i.serial_number, i.nomenclature, b.full_name AS borrower_name
           FROM checkouts c
           JOIN items i ON i.id = c.item_id
           JOIN borrowers b ON b.id = c.borrower_id
           WHERE c.checked_in_at IS NULL
           ORDER BY c.checked_out_at"""
    ).fetchall()


def close_checkout(
    conn, checkout_id: int, checked_in_by: int, condition_in: str, notes: str, send_to_maintenance: bool
) -> None:
    row = conn.execute("SELECT item_id FROM checkouts WHERE id = ?", (checkout_id,)).fetchone()
    conn.execute(
        """UPDATE checkouts
           SET checked_in_at = datetime('now'), checked_in_by = ?, condition_in = ?, notes = ?
           WHERE id = ?""",
        (checked_in_by, condition_in, notes, checkout_id),
    )
    set_item_status(conn, row["item_id"], "in_maintenance" if send_to_maintenance else "in_arms_room")
    conn.commit()


def item_history(conn, item_id: int):
    checkouts = conn.execute(
        """SELECT c.*, b.full_name AS borrower_name,
                  u1.username AS checked_out_by_name, u2.username AS checked_in_by_name
           FROM checkouts c
           JOIN borrowers b ON b.id = c.borrower_id
           JOIN users u1 ON u1.id = c.checked_out_by
           LEFT JOIN users u2 ON u2.id = c.checked_in_by
           WHERE c.item_id = ?
           ORDER BY c.checked_out_at DESC""",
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
    return checkouts, services


# -- service records -------------------------------------------------------------

def open_service_record(conn, item_id: int, logged_by: int, description: str, performed_by: str) -> int:
    cur = conn.execute(
        """INSERT INTO service_records (item_id, logged_by, description, performed_by)
           VALUES (?, ?, ?, ?)""",
        (item_id, logged_by, description, performed_by),
    )
    set_item_status(conn, item_id, "in_maintenance")
    conn.commit()
    return cur.lastrowid


def list_open_service_records(conn):
    return conn.execute(
        """SELECT s.*, i.serial_number, i.nomenclature
           FROM service_records s
           JOIN items i ON i.id = s.item_id
           WHERE s.status = 'open'
           ORDER BY s.opened_at"""
    ).fetchall()


def close_service_record(conn, record_id: int, closed_by: int, resolution: str) -> None:
    row = conn.execute("SELECT item_id FROM service_records WHERE id = ?", (record_id,)).fetchone()
    conn.execute(
        """UPDATE service_records
           SET status = 'closed', closed_at = datetime('now'), closed_by = ?, resolution = ?
           WHERE id = ?""",
        (closed_by, resolution, record_id),
    )
    set_item_status(conn, row["item_id"], "in_arms_room")
    conn.commit()
