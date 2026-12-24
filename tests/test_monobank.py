import httpx
import pytest

from finance_tracker.monobank import MAX_ATTEMPTS, REQUEST_INTERVAL_S, InvalidTokenError, MonobankClient, MonobankError
from finance_tracker.source import PeriodUnavailableError

TOKEN = "synthetic-token"


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_client(*responses: httpx.Response | Exception):
    requests: list[httpx.Request] = []
    queue = list(responses)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        response = queue.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    time = FakeTime()
    client = MonobankClient(TOKEN, transport=httpx.MockTransport(handle), sleep=time.sleep, clock=time.clock)
    return client, requests, time


def test_requests_carry_the_token_and_period():
    client, requests, _ = make_client(httpx.Response(200, json=[{"id": "tx"}]))
    assert client.statement("acc", 100, 200) == [{"id": "tx"}]
    assert requests[0].url.path == "/personal/statement/acc/100/200"
    assert requests[0].headers["X-Token"] == TOKEN


def test_requests_are_spaced_out():
    client, _, time = make_client(
        httpx.Response(200, json={}), httpx.Response(200, json=[]), httpx.Response(200, json=[])
    )
    client.client_info()
    assert time.sleeps == []
    time.now += 10
    client.statement("acc", 1, 2)
    time.now += REQUEST_INTERVAL_S + 1
    client.statement("acc", 1, 2)
    assert time.sleeps == [REQUEST_INTERVAL_S - 10]


def test_rate_limited_request_is_retried_after_the_interval():
    client, requests, time = make_client(httpx.Response(429), httpx.Response(200, json=[]))
    assert client.statement("acc", 1, 2) == []
    assert len(requests) == 2
    assert time.sleeps == [REQUEST_INTERVAL_S]


def test_rate_limit_retries_are_bounded():
    client, requests, _ = make_client(*[httpx.Response(429)] * MAX_ATTEMPTS)
    with pytest.raises(MonobankError):
        client.statement("acc", 1, 2)
    assert len(requests) == MAX_ATTEMPTS


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_token_fails_at_once_without_leaking_it(status):
    client, requests, _ = make_client(httpx.Response(status, json={"errorDescription": "Unknown 'X-Token'"}))
    with pytest.raises(InvalidTokenError, match="MONO_TOKEN") as error:
        client.client_info()
    assert len(requests) == 1
    assert TOKEN not in str(error.value)


def test_bad_request_for_a_statement_means_unavailable_period():
    client, _, _ = make_client(httpx.Response(400, json={"errorDescription": "invalid period"}))
    with pytest.raises(PeriodUnavailableError, match="invalid period"):
        client.statement("acc", 1, 2)


@pytest.mark.parametrize("failure", [httpx.Response(500), httpx.ConnectError("no network")])
def test_other_failures_are_reported(failure):
    client, _, _ = make_client(failure)
    with pytest.raises(MonobankError):
        client.client_info()
