"""Recalculate categories and internal transfers: `python -m finance_tracker.categorize`."""

import logging
import sqlite3
import sys
from collections.abc import Collection, Sequence

from finance_tracker import db
from finance_tracker.categories import INTERNAL, MerchantRule, RulesError, categorize, load_rules
from finance_tracker.config import load_settings, setup_logging
from finance_tracker.transfers import Movement, find_internal

log = logging.getLogger(__name__)


def reclassify(conn: sqlite3.Connection, rules: Sequence[MerchantRule], changed: Collection[str] | None = None) -> int:
    """Classify every transaction and return how many rows changed. The caller commits.

    `changed` limits only the logging of ambiguous transfers, so scheduled runs do not repeat old ones.
    """
    rows = conn.execute(
        "SELECT id, account_id, time, amount, description, mcc, category, is_internal FROM transactions"
    ).fetchall()
    internal, ambiguous = find_internal(Movement(r["id"], r["account_id"], r["time"], r["amount"]) for r in rows)
    for id_ in sorted(ambiguous if changed is None else ambiguous.intersection(changed)):
        log.warning("Possible internal transfer %s has several matches, left as is", id_)

    updates = []
    for row in rows:
        is_internal = row["id"] in internal
        category = INTERNAL if is_internal else categorize(row["description"], row["mcc"], row["amount"], rules)
        if (category, is_internal) != (row["category"], bool(row["is_internal"])):
            updates.append((category, is_internal, row["id"]))
    conn.executemany("UPDATE transactions SET category = ?, is_internal = ? WHERE id = ?", updates)
    return len(updates)


def main() -> int:
    settings = load_settings()
    setup_logging(settings.data_dir)
    try:
        rules = load_rules(settings.rules_path)
    except RulesError as exc:
        log.error("%s", exc)
        return 1
    conn = db.connect(settings.db_path)
    try:
        with conn:
            updated = reclassify(conn, rules)
    finally:
        conn.close()
    log.info("Applied %d merchant rules, %d transactions changed", len(rules), updated)
    return 0


if __name__ == "__main__":
    sys.exit(main())
