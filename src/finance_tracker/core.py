"""Sync logic: account selection, statement windows, history backfill and resuming."""

import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from finance_tracker import db
from finance_tracker.categories import MerchantRule, load_rules
from finance_tracker.categorize import reclassify
from finance_tracker.db import Change, SyncState
from finance_tracker.source import PeriodUnavailableError, StatementSource

DAY_S = 24 * 60 * 60
WINDOW_S = 31 * DAY_S
OVERLAP_S = 2 * DAY_S
"""Re-read on every run, because holds settle and change retroactively."""
STATEMENT_PAGE_LIMIT = 500
MAX_EMPTY_WINDOWS = 3

UAH = 980
SYNCED_ACCOUNT_TYPES = frozenset({"black", "white"})

log = logging.getLogger(__name__)


class SyncError(Exception):
    """The bank returned data the sync cannot process."""


@dataclass
class SyncStats:
    fetched: int = 0
    inserted: int = 0
    updated: int = 0


def run_sync(
    conn: sqlite3.Connection, source: StatementSource, rules_path: Path | None, now: Callable[[], int]
) -> bool:
    """Sync all accounts once and record the run. Returns False if the run failed."""
    run_id = db.start_run(conn)
    stats = SyncStats()
    status, error = "success", None
    try:
        rules = load_rules(rules_path)
        for account in sync_accounts(conn, source.client_info()):
            log.info("Syncing the %s card", account["type"])
            _AccountSync(conn, source, account["id"], rules, now, stats).run()
    except KeyboardInterrupt:
        status = "interrupted"
        raise
    except Exception as exc:
        status, error = "error", f"{type(exc).__name__}: {exc}"
        log.exception("Sync failed")
    finally:
        db.finish_run(
            conn, run_id, status, fetched=stats.fetched, inserted=stats.inserted, updated=stats.updated, error=error
        )
        log.info("Run %s: %d fetched, %d new, %d updated", status, stats.fetched, stats.inserted, stats.updated)
    return status == "success"


def sync_accounts(conn: sqlite3.Connection, client_info: dict[str, Any]) -> list[dict[str, Any]]:
    """Store and return UAH black and white card accounts, skipping everything else."""
    selected = []
    for account in client_info["accounts"]:
        if account["type"] not in SYNCED_ACCOUNT_TYPES:
            log.info("Skipping account: type %s is not tracked", account["type"])
        elif account["currencyCode"] != UAH:
            log.info("Skipping %s account: currency %s is not UAH", account["type"], account["currencyCode"])
        else:
            selected.append(account)
    if jars := client_info.get("jars"):
        log.info("Skipping %d jars: not tracked", len(jars))
    with conn:
        for account in selected:
            db.upsert_account(conn, account)
    return selected


def fetch_window(source: StatementSource, account_id: str, from_ts: int, to_ts: int) -> list[dict[str, Any]]:
    """Fetch all transactions of one window, following pages of STATEMENT_PAGE_LIMIT."""
    transactions: dict[str, dict[str, Any]] = {}
    while True:
        page = source.statement(account_id, from_ts, to_ts)
        transactions.update((tx["id"], tx) for tx in page)
        if len(page) < STATEMENT_PAGE_LIMIT:
            return list(transactions.values())
        oldest = page[-1]["time"]
        if oldest >= to_ts:
            raise SyncError(f"A full statement page does not go back beyond {db.to_local(to_ts)}")
        to_ts = oldest


@dataclass
class _AccountSync:
    conn: sqlite3.Connection
    source: StatementSource
    account_id: str
    rules: Sequence[MerchantRule]
    now: Callable[[], int]
    stats: SyncStats

    def run(self) -> None:
        state = db.load_state(self.conn, self.account_id)
        state = self._start() if state is None else self._catch_up(state)
        if not state.history_complete:
            self._backfill(state)

    def _start(self) -> SyncState:
        to_ts = self.now()
        from_ts = to_ts - WINDOW_S
        transactions = fetch_window(self.source, self.account_id, from_ts, to_ts)
        state = SyncState(
            self.account_id, from_ts, to_ts, empty_windows=0 if transactions else 1, history_complete=False
        )
        self._save(transactions, state)
        return state

    def _catch_up(self, state: SyncState) -> SyncState:
        target = self.now()
        from_ts = state.synced_to - OVERLAP_S
        while state.synced_to < target:
            to_ts = min(from_ts + WINDOW_S, target)
            transactions = fetch_window(self.source, self.account_id, from_ts, to_ts)
            state = replace(state, synced_to=to_ts)
            self._save(transactions, state)
            from_ts = to_ts
        return state

    def _backfill(self, state: SyncState) -> None:
        while state.empty_windows < MAX_EMPTY_WINDOWS:
            to_ts = state.synced_from
            from_ts = to_ts - WINDOW_S
            try:
                transactions = fetch_window(self.source, self.account_id, from_ts, to_ts)
            except PeriodUnavailableError as exc:
                log.warning("The bank returned no statement before %s: %s", db.to_local(to_ts), exc)
                break
            empty_windows = 0 if transactions else state.empty_windows + 1
            state = replace(state, synced_from=from_ts, empty_windows=empty_windows)
            self._save(transactions, state)
        self._save([], replace(state, history_complete=True))
        log.info("History is complete, checked back to %s", db.to_local(state.synced_from))

    def _save(self, transactions: list[dict[str, Any]], state: SyncState) -> None:
        """Store a window, its categories and the sync state in one database transaction."""
        changes = {}
        with self.conn:
            for tx in transactions:
                changes[tx["id"]] = db.upsert_transaction(self.conn, self.account_id, tx)
            changed = {id_ for id_, change in changes.items() if change is not Change.UNCHANGED}
            if changed:
                reclassify(self.conn, self.rules, changed)
            db.save_state(self.conn, state)
        inserted = sum(change is Change.INSERTED for change in changes.values())
        self.stats.fetched += len(transactions)
        self.stats.inserted += inserted
        self.stats.updated += len(changed) - inserted
        if transactions:
            log.info(
                "Stored %d transactions, covered %s to %s",
                len(transactions),
                db.to_local(state.synced_from),
                db.to_local(state.synced_to),
            )
