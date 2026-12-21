import re
from datetime import datetime
from pathlib import Path

import pytest
from conftest import BLACK, NOW, WHITE, make_tx

from finance_tracker import db
from finance_tracker.categories import MCC_CATEGORIES, MerchantRule, RulesError, categorize, load_rules
from finance_tracker.categorize import reclassify
from finance_tracker.transfers import MAX_TIME_DIFFERENCE_S

EXAMPLE_RULES = Path(__file__).parents[1] / "category_rules.example.toml"


def rule(pattern: str, category: str) -> MerchantRule:
    return MerchantRule(re.compile(pattern, re.IGNORECASE), category)


@pytest.fixture
def store(conn):
    db.upsert_account(conn, BLACK)
    db.upsert_account(conn, WHITE)

    def _store(account, *transactions, rules=()):
        for tx in transactions:
            db.upsert_transaction(conn, account["id"], tx)
        reclassify(conn, rules)

    return _store


def internal_ids(conn):
    return {
        row["id"] for row in conn.execute("SELECT id FROM transactions WHERE is_internal AND category = 'internal'")
    }


@pytest.mark.parametrize(
    ("description", "mcc", "amount", "expected"),
    [
        ("Blue Door Coffee #2", 5411, -100, "cafes_restaurants"),
        ("Corner Shop", 5411, -100, "groceries"),
        ("Hotel Example", 3500, -100, "travel"),
        ("Mystery", 1, -100, "other"),
        ("Mystery", None, -100, "other"),
        ("From a friend", 4829, 100, "income"),
        ("blue door coffee refund", 5814, 100, "cafes_restaurants"),
    ],
)
def test_categorize(description, mcc, amount, expected):
    assert categorize(description, mcc, amount, [rule("blue door coffee", "cafes_restaurants")]) == expected


def test_each_mcc_belongs_to_one_category():
    codes = [mcc for group in MCC_CATEGORIES.values() for c in group for mcc in (c if isinstance(c, range) else (c,))]
    assert len(codes) == len(set(codes))


def test_example_rules_are_valid():
    rules = load_rules(EXAMPLE_RULES)
    assert categorize("STREAMLY monthly", 1, -100, rules) == "subscriptions_digital"
    assert categorize("Upstreamly", 1, -100, rules) == "other"


@pytest.mark.parametrize(
    "content",
    [
        'contains = "Shop"',
        'contains = "Shop"\ncategory = "internal"',
        'contains = "Shop"\nregex = "Shop"\ncategory = "home"',
        'contains = ""\ncategory = "home"',
        'regex = "("\ncategory = "home"',
        "category =",
    ],
)
def test_invalid_rules_are_rejected(tmp_path, content):
    path = tmp_path / "rules.toml"
    path.write_text(f"[[rules]]\n{content}\n", encoding="utf-8")
    with pytest.raises(RulesError):
        load_rules(path)


def test_missing_configured_rules_file_is_an_error(tmp_path):
    with pytest.raises(RulesError):
        load_rules(tmp_path / "missing.toml")


def test_changed_rules_are_applied_to_stored_transactions(conn, store):
    store(BLACK, make_tx("tx", description="Corner Shop"))
    reclassify(conn, [rule("corner", "home")])
    assert conn.execute("SELECT category FROM transactions").fetchone()["category"] == "home"


def test_transfer_between_own_cards_is_internal_despite_rules(conn, store):
    any_merchant = rule("", "home")
    store(BLACK, make_tx("out", NOW, -50_000), make_tx("purchase", NOW, -300), rules=[any_merchant])
    store(WHITE, make_tx("in", NOW + MAX_TIME_DIFFERENCE_S, 50_000), rules=[any_merchant])
    assert internal_ids(conn) == {"out", "in"}


def test_pair_outside_the_time_limit_is_not_internal(conn, store):
    store(BLACK, make_tx("out", NOW, -50_000))
    store(WHITE, make_tx("in", NOW + MAX_TIME_DIFFERENCE_S + 1, 50_000))
    assert internal_ids(conn) == set()


def test_same_account_refund_is_not_internal(conn, store):
    store(BLACK, make_tx("purchase", NOW, -50_000), make_tx("refund", NOW + 60, 50_000))
    assert internal_ids(conn) == set()


def test_ambiguous_pair_is_logged_and_left_unmarked(conn, store, caplog):
    store(BLACK, make_tx("out", NOW, -50_000))
    store(WHITE, make_tx("in-1", NOW + 10, 50_000))
    assert internal_ids(conn) == {"out", "in-1"}

    store(WHITE, make_tx("in-2", NOW + 20, 50_000))

    assert internal_ids(conn) == set()
    assert all(id_ in caplog.text for id_ in ("out", "in-1", "in-2"))


def test_old_ambiguity_is_not_logged_again(conn, store, caplog):
    store(BLACK, make_tx("out", NOW, -50_000))
    store(WHITE, make_tx("in-1", NOW + 10, 50_000), make_tx("in-2", NOW + 20, 50_000))
    caplog.clear()
    reclassify(conn, [], changed={"unrelated"})
    assert caplog.text == ""


def test_spending_view_has_positive_amounts_without_internal_transfers(conn, store):
    store(BLACK, make_tx("out", NOW, -50_000), make_tx("purchase", NOW, -12_345), make_tx("salary", NOW, 900_000))
    store(WHITE, make_tx("in", NOW + 5, 50_000))

    rows = conn.execute("SELECT * FROM v_spending").fetchall()

    assert [(row["id"], row["amount"], row["category"], row["card"]) for row in rows] == [
        ("purchase", 123.45, "groceries", "black")
    ]
    directions = {row["id"]: (row["direction"], row["amount"]) for row in conn.execute("SELECT * FROM v_transactions")}
    assert directions["salary"] == ("income", 9000.0)
    assert directions["purchase"] == ("expense", -123.45)


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ("2025-01-31T21:59:59+00:00", "2025-01-31 23:59:59"),
        ("2025-01-31T22:00:00+00:00", "2025-02-01 00:00:00"),
        ("2025-06-30T20:59:59+00:00", "2025-06-30 23:59:59"),
        ("2025-06-30T21:00:00+00:00", "2025-07-01 00:00:00"),
    ],
)
def test_dates_are_in_kyiv_time_at_midnight(conn, store, utc, expected):
    store(BLACK, make_tx("tx", int(datetime.fromisoformat(utc).timestamp())))
    row = conn.execute("SELECT datetime, date FROM v_spending").fetchone()
    assert (row["datetime"], row["date"]) == (expected, expected[:10])
