"""What the sync core needs from a bank client, independent of any HTTP library."""

from typing import Any, Protocol


class PeriodUnavailableError(Exception):
    """The bank refused to return a statement for the requested period."""


class StatementSource(Protocol):
    def client_info(self) -> dict[str, Any]: ...

    def statement(self, account_id: str, from_ts: int, to_ts: int) -> list[dict[str, Any]]:
        """Return up to 500 transactions, newest first. Times are Unix seconds (UTC).

        Raises PeriodUnavailableError if the bank rejects the period.
        """
        ...
