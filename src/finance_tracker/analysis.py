"""Spending analysis for `notebooks/spending.ipynb`. Amounts are in UAH, months are in Europe/Kyiv time."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pandas as pd

from finance_tracker.categories import OTHER, TRANSFERS_OUT

BASELINE_MONTHS = 3
DEFAULT_LIMIT = 20


class NoSpendingError(Exception):
    """The database has no spending to analyze."""


def load_spending(db_path: Path) -> pd.DataFrame:
    """Read `v_spending` over a read-only connection and add a monthly period column `month`."""
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        spending = pd.read_sql("SELECT * FROM v_spending ORDER BY datetime", conn, parse_dates=["datetime", "date"])
    if spending.empty:
        raise NoSpendingError("No spending in the database, run the sync first")
    return spending.assign(month=spending["date"].dt.to_period("M"), mcc=spending["mcc"].astype("Int64"))


def complete_months(spending: pd.DataFrame, count: int, today: date) -> pd.PeriodIndex:
    """Return up to `count` months before the current one, starting no earlier than the first spending."""
    last = _month_of(today) - 1
    first = max(last - count + 1, spending["month"].min())
    return pd.period_range(first, last, freq="M")


def with_current_month(months: pd.PeriodIndex, today: date) -> pd.PeriodIndex:
    return months.append(pd.PeriodIndex([_month_of(today)]))


def monthly_totals(spending: pd.DataFrame, months: pd.PeriodIndex) -> pd.Series:
    """Months without spending are zeros, so they count in the average."""
    return spending.groupby("month")["amount"].sum().reindex(months, fill_value=0.0)


def category_by_month(spending: pd.DataFrame, months: pd.PeriodIndex) -> pd.DataFrame:
    """Return amounts with categories in rows, the largest first, and months in columns."""
    table = _within(spending, months).pivot_table(
        index="category", columns="month", values="amount", aggfunc="sum", fill_value=0.0
    )
    table = table.reindex(columns=months, fill_value=0.0)
    return table.loc[table.sum(axis=1).sort_values(ascending=False).index]


def category_shares(spending: pd.DataFrame, months: pd.PeriodIndex) -> pd.DataFrame:
    total = category_by_month(spending, months).sum(axis=1)
    return pd.DataFrame({"total": total, "per_month": total / len(months), "share_pct": _share_pct(total)})


def compare_last_month(spending: pd.DataFrame, today: date) -> pd.DataFrame:
    """Compare the last complete month with the average of up to BASELINE_MONTHS months before it."""
    months = complete_months(spending, BASELINE_MONTHS + 1, today)
    table = category_by_month(spending, months)
    result = pd.DataFrame({"last_month": table[months[-1]], "average_before": table[months[:-1]].mean(axis=1)})
    result["change"] = result["last_month"] - result["average_before"]
    return result.sort_values("change", ascending=False)


def top_merchants(
    spending: pd.DataFrame, months: pd.PeriodIndex, by: str = "total", limit: int = DEFAULT_LIMIT
) -> pd.DataFrame:
    """Return the largest merchants by `total` or by `purchases`, without transfers to people."""
    purchases = _within(spending, months)
    purchases = purchases[purchases["category"] != TRANSFERS_OUT]
    return _by_merchant(purchases).sort_values(by, ascending=False).head(limit)


def transfers_by_recipient(spending: pd.DataFrame, months: pd.PeriodIndex) -> pd.DataFrame:
    transfers = _by_merchant(_in_category(_within(spending, months), TRANSFERS_OUT))
    transfers = transfers.rename(columns={"purchases": "transfers"}).rename_axis("recipient")
    return transfers.assign(share_pct=_share_pct(transfers["total"]))


def largest_expenses(spending: pd.DataFrame, months: pd.PeriodIndex, limit: int = DEFAULT_LIMIT) -> pd.DataFrame:
    columns = ["date", "merchant", "category", "amount"]
    return _within(spending, months).nlargest(limit, "amount")[columns].reset_index(drop=True)


def unrecognized_merchants(spending: pd.DataFrame, months: pd.PeriodIndex) -> pd.DataFrame:
    """Return merchants from the `other` category with their MCC, the candidates for new category rules."""
    return _by_merchant(_in_category(_within(spending, months), OTHER), ["merchant", "mcc"])


def _month_of(day: date) -> pd.Period:
    return pd.Period(day, freq="M")


def _within(spending: pd.DataFrame, months: pd.PeriodIndex) -> pd.DataFrame:
    return spending[spending["month"].isin(months)]


def _in_category(spending: pd.DataFrame, category: str) -> pd.DataFrame:
    return spending[spending["category"] == category]


def _by_merchant(spending: pd.DataFrame, keys: str | list[str] = "merchant") -> pd.DataFrame:
    grouped = spending.groupby(keys, dropna=False)["amount"].agg(total="sum", purchases="count")
    return grouped.sort_values("total", ascending=False)


def _share_pct(total: pd.Series) -> pd.Series:
    return total / total.sum() * 100
