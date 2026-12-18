"""Short SQLite transactions shared by the API and the exclusively locked worker."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from filelock import FileLock

from app.config import ROOT, Settings
from app.domain.errors import LabError

TABLES = frozenset({
    "studies", "study_events", "qc_experiments", "qc_runs", "qc_events", "qc_accesses",
})


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = settings.data_dir / "research.sqlite3"

    def initialize(self) -> None:
        with FileLock(str(self.path) + ".init.lock", timeout=15):
            with self.connection() as conn:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    tables = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                    if tables:
                        raise RuntimeError("Unknown database schema. Use a new workspace.")
                    conn.execute("PRAGMA journal_mode=DELETE")
                    conn.executescript((ROOT / "contracts/schema.sql").read_text())
                elif version != 1:
                    raise RuntimeError("Unsupported database version; do not downgrade an existing workspace.")

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.commit()
        except BaseException:
            if write:
                conn.rollback()
            raise
        finally:
            conn.close()

    def study(self, identity: str) -> dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM studies WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise LabError("NOT_FOUND", "Study not found.", 404)
        return unpack(row)


def unpack(row: sqlite3.Row | dict) -> dict:
    item = dict(row)
    for key in list(item):
        if key.endswith("_json"):
            value = item.pop(key)
            item[key[:-5]] = json.loads(value) if value is not None else None
    return item


def insert(conn: sqlite3.Connection, table: str, values: dict) -> None:
    if table not in TABLES:
        raise ValueError("Unknown internal table")
    if not all(key.replace("_", "").isalnum() for key in values):
        raise ValueError("Invalid internal column")
    columns = ",".join(values)
    placeholders = ",".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", list(values.values()))
