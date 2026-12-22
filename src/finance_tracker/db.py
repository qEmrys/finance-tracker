"""SQLite schema and storage. Amounts are integers in kopiykas, times are Unix seconds (UTC)."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Kyiv")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    currency_code INTEGER NOT NULL,
    masked_pan TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts (id),
    time INTEGER NOT NULL,
    local_time TEXT NOT NULL,
    description TEXT NOT NULL,
    mcc INTEGER,
    hold INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    category TEXT,
    is_internal INTEGER NOT NULL DEFAULT 0,
    is_cancelled INTEGER NOT NULL DEFAULT 0,
    raw TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state (
    account_id TEXT PRIMARY KEY REFERENCES accounts (id),
    synced_from INTEGER NOT NULL,
    synced_to INTEGER NOT NULL,
    empty_windows INTEGER NOT NULL,
    history_complete INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    fetched INTEGER NOT NULL DEFAULT 0,
    inserted INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE VIEW IF NOT EXISTS v_transactions AS
SELECT
    t.id,
    t.local_time AS datetime,
    substr(t.local_time, 1, 10) AS date,
    t.amount / 100.0 AS amount,
    CASE WHEN t.amount < 0 THEN 'expense' ELSE 'income' END AS direction,
    t.category,
    t.description AS merchant,
    t.mcc,
    a.type AS card,
    t.hold,
    t.is_internal,
    t.is_cancelled
FROM transactions t
JOIN accounts a ON a.id = t.account_id;

CREATE VIEW IF NOT EXISTS v_spending AS
SELECT id, datetime, date, -amount AS amount, category, merchant, mcc, card, hold
FROM v_transactions
WHERE direction = 'expense' AND NOT is_internal AND NOT is_cancelled;
"""

ADD_IS_CANCELLED = """
BEGIN;
DROP VIEW IF EXISTS v_spending;
DROP VIEW IF EXISTS v_transactions;
ALTER TABLE transactions ADD COLUMN is_cancelled INTEGER NOT NULL DEFAULT 0;
COMMIT;
"""


class Change(Enum):
    INSERTED = "inserted"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class SyncState:
    """The contiguous period [synced_from, synced_to] already stored for an account."""

    account_id: str
    synced_from: int
    synced_to: int
    empty_windows: int
    """Consecutive empty windows at the old end of the period."""
    history_complete: bool


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(transactions)")}
    if columns and "is_cancelled" not in columns:
        conn.executescript(ADD_IS_CANCELLED)
    conn.executescript(SCHEMA)
    return conn


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def to_local(ts: int) -> str:
    return datetime.fromtimestamp(ts, LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def upsert_account(conn: sqlite3.Connection, account: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO accounts (id, type, currency_code, masked_pan) VALUES (?, ?, ?, ?)
        ON CONFLICT (id) DO UPDATE SET
            type = excluded.type, currency_code = excluded.currency_code, masked_pan = excluded.masked_pan
        """,
        (account["id"], account["type"], account["currencyCode"], ", ".join(account.get("maskedPan", []))),
    )


def upsert_transaction(conn: sqlite3.Connection, account_id: str, tx: dict[str, Any]) -> Change:
    """Store a transaction as returned by the API. `updated_at` moves only when something changed."""
    raw = json.dumps(tx, ensure_ascii=False, sort_keys=True)
    stored = conn.execute("SELECT raw FROM transactions WHERE id = ?", (tx["id"],)).fetchone()
    if stored and stored["raw"] == raw:
        return Change.UNCHANGED
    now = utc_now()
    conn.execute(
        """
        INSERT INTO transactions
            (id, account_id, time, local_time, description, mcc, hold, amount, raw, first_seen, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (id) DO UPDATE SET
            time = excluded.time, local_time = excluded.local_time, description = excluded.description,
            mcc = excluded.mcc, hold = excluded.hold, amount = excluded.amount, raw = excluded.raw,
            updated_at = excluded.updated_at
        """,
        (
            tx["id"],
            account_id,
            tx["time"],
            to_local(tx["time"]),
            tx.get("description", ""),
            tx.get("mcc"),
            tx.get("hold", False),
            tx["amount"],
            raw,
            now,
            now,
        ),
    )
    return Change.UPDATED if stored else Change.INSERTED


def load_state(conn: sqlite3.Connection, account_id: str) -> SyncState | None:
    row = conn.execute("SELECT * FROM sync_state WHERE account_id = ?", (account_id,)).fetchone()
    if row is None:
        return None
    return SyncState(
        account_id=row["account_id"],
        synced_from=row["synced_from"],
        synced_to=row["synced_to"],
        empty_windows=row["empty_windows"],
        history_complete=bool(row["history_complete"]),
    )


def save_state(conn: sqlite3.Connection, state: SyncState) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO sync_state (account_id, synced_from, synced_to, empty_windows, history_complete)
        VALUES (?, ?, ?, ?, ?)
        """,
        (state.account_id, state.synced_from, state.synced_to, state.empty_windows, state.history_complete),
    )


def start_run(conn: sqlite3.Connection) -> int:
    with conn:
        cursor = conn.execute("INSERT INTO runs (started_at, status) VALUES (?, 'running')", (utc_now(),))
    return cursor.lastrowid


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    status: str,
    *,
    fetched: int,
    inserted: int,
    updated: int,
    error: str | None = None,
) -> None:
    with conn:
        conn.execute(
            """
            UPDATE runs SET finished_at = ?, status = ?, fetched = ?, inserted = ?, updated = ?, error = ?
            WHERE id = ?
            """,
            (utc_now(), status, fetched, inserted, updated, error, run_id),
        )
