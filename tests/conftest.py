from collections.abc import Iterator
from typing import Any

import pytest

from finance_tracker import db
from finance_tracker.core import STATEMENT_PAGE_LIMIT
from finance_tracker.source import PeriodUnavailableError

NOW = 1_750_000_000
BLACK = {"id": "acc-black", "type": "black", "currencyCode": 980, "maskedPan": ["444444******0001"]}
WHITE = {"id": "acc-white", "type": "white", "currencyCode": 980, "maskedPan": ["444444******0002"]}


def make_tx(id_: str, time: int = NOW, amount: int = -10_000, **fields: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "time": time,
        "description": "Corner Shop",
        "mcc": 5411,
        "hold": False,
        "amount": amount,
    } | fields


class FakeSource:
    """In-memory bank with the paging behaviour of the real API."""

    def __init__(self, accounts: list[dict[str, Any]], transactions: dict[str, list[dict[str, Any]]]) -> None:
        self.accounts = accounts
        self.transactions = transactions
        self.oldest_available: int | None = None
        self.interrupt_after: int | None = None
        self.calls: list[tuple[str, int, int]] = []

    def client_info(self) -> dict[str, Any]:
        return {"accounts": self.accounts, "jars": [{"id": "jar-1"}]}

    def statement(self, account_id: str, from_ts: int, to_ts: int) -> list[dict[str, Any]]:
        if self.interrupt_after is not None and len(self.calls) >= self.interrupt_after:
            raise KeyboardInterrupt
        self.calls.append((account_id, from_ts, to_ts))
        if self.oldest_available is not None and from_ts < self.oldest_available:
            raise PeriodUnavailableError("HTTP 400 period is too old")
        found = [tx for tx in self.transactions.get(account_id, []) if from_ts <= tx["time"] <= to_ts]
        return sorted(found, key=lambda tx: tx["time"], reverse=True)[:STATEMENT_PAGE_LIMIT]


@pytest.fixture
def conn() -> Iterator[db.sqlite3.Connection]:
    connection = db.connect(":memory:")
    yield connection
    connection.close()
