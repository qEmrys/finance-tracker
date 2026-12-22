"""Detection of transfers between the owner's own cards."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

MAX_TIME_DIFFERENCE_S = 5 * 60
TRANSFER_MCC = 4829


@dataclass(frozen=True)
class Movement:
    id: str
    account_id: str
    time: int
    amount: int
    description: str
    mcc: int | None


def find_internal(movements: Iterable[Movement]) -> tuple[set[str], set[str]]:
    """Return ids of internal transfer legs and ids of legs with more than one possible match."""
    by_amount: dict[int, list[Movement]] = defaultdict(list)
    for movement in movements:
        if movement.mcc == TRANSFER_MCC:
            by_amount[movement.amount].append(movement)

    matches: dict[str, set[str]] = defaultdict(set)
    for amount, expenses in by_amount.items():
        if amount >= 0:
            continue
        for expense in expenses:
            for income in by_amount.get(-amount, []):
                if _is_match(expense, income):
                    matches[expense.id].add(income.id)
                    matches[income.id].add(expense.id)

    internal = {id_ for id_, found in matches.items() if len(found) == 1 and matches[next(iter(found))] == {id_}}
    return internal, matches.keys() - internal


def _is_match(expense: Movement, income: Movement) -> bool:
    return expense.account_id != income.account_id and abs(expense.time - income.time) <= MAX_TIME_DIFFERENCE_S
