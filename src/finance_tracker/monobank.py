"""HTTP client for the Monobank personal API (read-only)."""

import logging
import time
from collections.abc import Callable
from typing import Any, Self

import httpx

from finance_tracker.source import PeriodUnavailableError

BASE_URL = "https://api.monobank.ua"
REQUEST_INTERVAL_S = 62.0
HTTP_TIMEOUT_S = 30.0
MAX_ATTEMPTS = 5

log = logging.getLogger(__name__)


class MonobankError(Exception):
    """The API request failed."""


class InvalidTokenError(MonobankError):
    """The API rejected the token."""


class MonobankClient:
    """Keeps at least REQUEST_INTERVAL_S between requests, sleeping when needed."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = httpx.Client(
            base_url=BASE_URL, headers={"X-Token": token}, timeout=HTTP_TIMEOUT_S, transport=transport
        )
        self._sleep = sleep
        self._clock = clock
        self._last_request_at: float | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._http.close()

    def client_info(self) -> dict[str, Any]:
        return self._parse(self._get("/personal/client-info"))

    def statement(self, account_id: str, from_ts: int, to_ts: int) -> list[dict[str, Any]]:
        response = self._get(f"/personal/statement/{account_id}/{from_ts}/{to_ts}")
        if response.status_code == httpx.codes.BAD_REQUEST:
            raise PeriodUnavailableError(_error_text(response))
        return self._parse(response)

    def _get(self, path: str) -> httpx.Response:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._wait_for_turn()
            try:
                response = self._http.get(path)
            except httpx.TransportError as exc:
                raise MonobankError(f"Monobank API is unreachable: {exc!r}") from exc
            finally:
                self._last_request_at = self._clock()
            if response.status_code != httpx.codes.TOO_MANY_REQUESTS:
                return response
            log.warning("Rate limited by Monobank (attempt %d of %d)", attempt, MAX_ATTEMPTS)
        raise MonobankError(f"Still rate limited after {MAX_ATTEMPTS} attempts")

    def _wait_for_turn(self) -> None:
        if self._last_request_at is None:
            return
        delay = self._last_request_at + REQUEST_INTERVAL_S - self._clock()
        if delay > 0:
            self._sleep(delay)

    @staticmethod
    def _parse(response: httpx.Response) -> Any:
        if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            raise InvalidTokenError(f"Monobank rejected the token, check MONO_TOKEN: {_error_text(response)}")
        if response.status_code != httpx.codes.OK:
            raise MonobankError(f"Monobank API error: {_error_text(response)}")
        return response.json()


def _error_text(response: httpx.Response) -> str:
    return f"HTTP {response.status_code} {response.text[:200]}"
