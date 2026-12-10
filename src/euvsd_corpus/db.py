"""SQLite helpers."""

from __future__ import annotations

import datetime as dt
import sqlite3
from importlib import resources
from pathlib import Path


def utc_now() -> str:
    """UTC timestamp with an explicit offset, for provenance columns."""
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (and initialise) the corpus database."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(resources.files("euvsd_corpus").joinpath("schema.sql").read_text("utf-8"))
    return con


def begin_if_needed(con: sqlite3.Connection) -> None:
    """Start a transaction unless one is already open.

    A ``SAVEPOINT`` opened outside a transaction starts one, and releasing that
    outermost savepoint commits it. Per-record savepoints therefore need an outer
    transaction, otherwise every record is its own disk commit.
    """
    if not con.in_transaction:
        con.execute("BEGIN")


def get_or_create(con: sqlite3.Connection, table: str, id_col: str, name: str) -> int:
    """Return the id of ``name`` in a (table, id_col) pair from our fixed schema."""
    if table not in {"keywords", "countries", "languages"}:
        raise ValueError(table)
    row = con.execute(f"SELECT {id_col} FROM {table} WHERE name=?", (name,)).fetchone()
    if row:
        return row[0]
    return con.execute(f"INSERT INTO {table}(name) VALUES(?)", (name,)).lastrowid
