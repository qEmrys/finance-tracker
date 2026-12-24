from datetime import date, datetime

import pandas as pd
import pytest
from conftest import BLACK, WHITE, make_tx

from finance_tracker import analysis, db
from finance_tracker.categorize import reclassify
from finance_tracker.transfers import TRANSFER_MCC

TODAY = date(2025, 6, 10)
SHOPPING_MCC = 5311
UNKNOWN_MCC = 7399


def on(day: str) -> int:
    return int(datetime.fromisoformat(f"{day}T12:00").replace(tzinfo=db.LOCAL_TZ).timestamp())


def periods(*months: str) -> pd.PeriodIndex:
    return pd.PeriodIndex(months, freq="M")


@pytest.fixture
def load(tmp_path):
    def _load(*transactions):
        path = tmp_path / "finance.sqlite3"
        conn = db.connect(path)
        db.upsert_account(conn, BLACK)
        for tx in transactions:
            db.upsert_transaction(conn, BLACK["id"], tx)
        reclassify(conn, [])
        conn.commit()
        conn.close()
        return analysis.load_spending(path)

    return _load


@pytest.fixture
def spending(load):
    """March has no spending, June 2025 is the current month."""
    return load(
        make_tx("feb", on("2025-02-10"), -30_000),
        make_tx("apr", on("2025-04-10"), -60_000),
        make_tx("may-food", on("2025-05-10"), -50_000),
        make_tx("may-shop", on("2025-05-11"), -20_000, mcc=SHOPPING_MCC, description="Example Mall"),
        make_tx("june", on("2025-06-05"), -99_000),
    )


def test_complete_months_exclude_the_current_one_and_start_with_the_data(spending):
    assert list(analysis.complete_months(spending, 2, TODAY)) == list(periods("2025-04", "2025-05"))
    clipped = analysis.complete_months(spending, 12, TODAY)
    assert list(clipped) == list(periods("2025-02", "2025-03", "2025-04", "2025-05"))
    assert analysis.with_current_month(clipped, TODAY)[-1] == pd.Period("2025-06", freq="M")


def test_month_without_spending_counts_in_the_average(spending):
    totals = analysis.monthly_totals(spending, analysis.complete_months(spending, 12, TODAY))
    assert totals.tolist() == [300, 0, 600, 700]
    assert totals.mean() == 400


def test_month_boundary_is_in_kyiv_time(load):
    midnight = int(datetime(2025, 5, 1, tzinfo=db.LOCAL_TZ).timestamp())
    spending = load(make_tx("april", midnight - 1), make_tx("may", midnight))
    assert spending["month"].astype(str).tolist() == ["2025-04", "2025-05"]


def test_categories_by_month_and_shares(spending):
    months = periods("2025-03", "2025-04", "2025-05")

    table = analysis.category_by_month(spending, months)
    shares = analysis.category_shares(spending, months)

    assert table.index.tolist() == ["groceries", "shopping"]
    assert table.loc["groceries"].tolist() == [0, 600, 500]
    assert table.loc["shopping"].tolist() == [0, 0, 200]
    assert shares["total"].tolist() == [1100, 200]
    assert shares["share_pct"].sum() == pytest.approx(100)
    assert shares.loc["shopping", "per_month"] == pytest.approx(200 / 3)


def test_last_complete_month_is_compared_with_three_before(spending):
    comparison = analysis.compare_last_month(spending, TODAY)
    assert comparison.loc["groceries"].tolist() == [500, 300, 200]
    assert comparison.loc["shopping"].tolist() == [200, 0, 200]


def test_transfers_are_grouped_by_recipient_and_kept_out_of_merchants(load):
    def transfer(id_, amount, recipient):
        return make_tx(id_, on("2025-05-10"), amount, mcc=TRANSFER_MCC, description=recipient)

    spending = load(
        transfer("a-1", -10_000, "Recipient A"),
        transfer("b", -10_000, "Recipient B"),
        transfer("a-2", -20_000, "Recipient A"),
        make_tx("shop-1", on("2025-05-10"), -5_000),
        make_tx("shop-2", on("2025-05-10"), -5_000),
        make_tx("mall", on("2025-05-10"), -40_000, description="Example Mall"),
    )
    months = periods("2025-05")

    recipients = analysis.transfers_by_recipient(spending, months)

    assert recipients.index.tolist() == ["Recipient A", "Recipient B"]
    assert recipients.loc["Recipient A"].tolist() == [300, 2, 75]
    assert analysis.top_merchants(spending, months).index.tolist() == ["Example Mall", "Corner Shop"]
    assert analysis.top_merchants(spending, months, by="purchases").index.tolist() == ["Corner Shop", "Example Mall"]


def test_largest_expenses_are_limited_to_the_period(spending):
    largest = analysis.largest_expenses(spending, periods("2025-04", "2025-05"), limit=2)
    assert largest["amount"].tolist() == [600, 500]


def test_unrecognized_merchants_keep_a_missing_mcc(load):
    day = on("2025-05-10")
    spending = load(
        make_tx("known", day),
        make_tx("unknown", day, -20_000, mcc=UNKNOWN_MCC, description="Mystery"),
        make_tx("no-mcc", day, -10_000, mcc=None, description="Nameless"),
    )
    unrecognized = analysis.unrecognized_merchants(spending, periods("2025-05"))
    assert unrecognized.index.get_level_values("merchant").tolist() == ["Mystery", "Nameless"]


def test_internal_transfers_are_not_analyzed(tmp_path):
    path = tmp_path / "finance.sqlite3"
    conn = db.connect(path)
    for account, amount in ((BLACK, -50_000), (WHITE, 50_000)):
        db.upsert_account(conn, account)
        tx = make_tx(account["id"], on("2025-05-10"), amount, mcc=TRANSFER_MCC)
        db.upsert_transaction(conn, account["id"], tx)
    reclassify(conn, [])
    conn.commit()
    conn.close()
    with pytest.raises(analysis.NoSpendingError):
        analysis.load_spending(path)
