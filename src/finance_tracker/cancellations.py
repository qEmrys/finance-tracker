"""Matching of cancelled payments with their cancellations."""

from collections import defaultdict
from collections.abc import Iterable

from finance_tracker.transfers import Movement

# Monobank names the cancellation of a payment to "X" as "Скасування. X" and has no other marker for it.
CANCELLATION_PREFIX = "Скасування. "


def find_cancelled(movements: Iterable[Movement]) -> tuple[set[str], set[str]]:
    """Return ids of cancelled payments with their cancellations, and ids of cancellations without a payment.

    A cancellation is matched with the latest earlier payment of the same amount to the same merchant and account.
    """
    cancelled: set[str] = set()
    unmatched: set[str] = set()
    open_payments: dict[tuple[str, str, int], list[str]] = defaultdict(list)
    for movement in sorted(movements, key=lambda m: (m.time, m.amount)):
        if movement.amount < 0:
            open_payments[movement.account_id, movement.description, -movement.amount].append(movement.id)
        elif movement.description.startswith(CANCELLATION_PREFIX):
            merchant = movement.description.removeprefix(CANCELLATION_PREFIX)
            payments = open_payments[movement.account_id, merchant, movement.amount]
            if payments:
                cancelled |= {payments.pop(), movement.id}
            else:
                unmatched.add(movement.id)
    return cancelled, unmatched
