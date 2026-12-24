import pytest
from conftest import BLACK, NOW, WHITE, FakeSource, make_tx

from finance_tracker import db
from finance_tracker.core import (
    DAY_S,
    MAX_EMPTY_WINDOWS,
    OVERLAP_S,
    STATEMENT_PAGE_LIMIT,
    WINDOW_S,
    SyncError,
    fetch_window,
    run_sync,
    sync_accounts,
)

API_MAX_WINDOW_S = 2_682_000


def sync(conn, source, now=NOW, rules_path=None):
    return run_sync(conn, source, rules_path, now=lambda: now)


def stored_ids(conn):
    return {row["id"] for row in conn.execute("SELECT id FROM transactions")}


def last_run(conn):
    return conn.execute("SELECT * FROM runs ORDER BY id DESC").fetchone()


def test_only_uah_black_and_white_accounts_are_selected(conn):
    accounts = [
        BLACK,
        WHITE,
        BLACK | {"id": "acc-fop", "type": "fop"},
        BLACK | {"id": "acc-usd", "currencyCode": 840},
        BLACK | {"id": "acc-eaid", "type": "eAid"},
    ]
    selected = sync_accounts(conn, {"accounts": accounts, "jars": [{"id": "jar-1", "currencyCode": 980}]})

    assert [account["id"] for account in selected] == ["acc-black", "acc-white"]
    rows = [tuple(row) for row in conn.execute("SELECT * FROM accounts ORDER BY id")]
    assert rows == [
        ("acc-black", "black", 980, "444444******0001"),
        ("acc-white", "white", 980, "444444******0002"),
    ]


def test_history_is_read_in_adjacent_windows_within_the_api_limit(conn):
    source = FakeSource([BLACK], {"acc-black": [make_tx("old", NOW - 80 * DAY_S)]})

    assert sync(conn, source)

    assert all(0 < to_ts - from_ts <= API_MAX_WINDOW_S for _, from_ts, to_ts in source.calls)
    assert source.calls[0][2] == NOW
    for (_, newer_from, _), (_, _, older_to) in zip(source.calls, source.calls[1:], strict=False):
        assert older_to == newer_from
    assert stored_ids(conn) == {"old"}


def test_full_page_is_followed_until_a_shorter_one():
    transactions = [make_tx(f"tx-{i}", NOW - i * 60) for i in range(STATEMENT_PAGE_LIMIT * 2 + 10)]
    source = FakeSource([BLACK], {"acc-black": transactions})

    fetched = fetch_window(source, "acc-black", NOW - WINDOW_S, NOW)

    assert {tx["id"] for tx in fetched} == {tx["id"] for tx in transactions}
    assert len(fetched) == len(transactions)
    assert source.calls[1][2] == transactions[STATEMENT_PAGE_LIMIT - 1]["time"]


def test_exactly_one_full_page_triggers_one_more_request():
    transactions = [make_tx(f"tx-{i}", NOW - i * 60) for i in range(STATEMENT_PAGE_LIMIT)]
    source = FakeSource([BLACK], {"acc-black": transactions})

    assert len(fetch_window(source, "acc-black", NOW - WINDOW_S, NOW)) == STATEMENT_PAGE_LIMIT
    assert len(source.calls) == 2


def test_page_that_makes_no_progress_is_an_error():
    transactions = [make_tx(f"tx-{i}", NOW) for i in range(STATEMENT_PAGE_LIMIT)]
    source = FakeSource([BLACK], {"acc-black": transactions})

    with pytest.raises(SyncError):
        fetch_window(source, "acc-black", NOW - WINDOW_S, NOW)


def test_history_stops_after_consecutive_empty_windows(conn):
    beyond_gap = make_tx("beyond-gap", NOW - (MAX_EMPTY_WINDOWS + 2) * WINDOW_S)
    source = FakeSource([BLACK], {"acc-black": [make_tx("recent", NOW - DAY_S), beyond_gap]})

    assert sync(conn, source)

    assert len(source.calls) == 1 + MAX_EMPTY_WINDOWS
    assert stored_ids(conn) == {"recent"}
    assert db.load_state(conn, "acc-black").history_complete


def test_short_gap_does_not_stop_history(conn):
    after_gap = make_tx("after-gap", NOW - int(2.5 * WINDOW_S))
    source = FakeSource([BLACK], {"acc-black": [make_tx("recent", NOW - DAY_S), after_gap]})

    assert sync(conn, source)

    assert stored_ids(conn) == {"recent", "after-gap"}
    assert len(source.calls) == 3 + MAX_EMPTY_WINDOWS


def test_too_old_period_ends_history_without_failing_the_run(conn, caplog):
    source = FakeSource([BLACK, WHITE], {"acc-black": [make_tx("recent", NOW - DAY_S)]})
    source.oldest_available = NOW - 2 * WINDOW_S

    assert sync(conn, source)

    state = db.load_state(conn, "acc-black")
    assert state.history_complete
    assert state.synced_from == NOW - 2 * WINDOW_S
    assert f"no statement before {db.to_local(NOW - 2 * WINDOW_S)}" in caplog.text
    assert db.load_state(conn, "acc-white").history_complete
    assert last_run(conn)["status"] == "success"


def test_rejected_current_period_fails_the_run(conn):
    source = FakeSource([BLACK], {})
    source.oldest_available = NOW

    assert not sync(conn, source)

    assert last_run(conn)["status"] == "error"
    assert "period is too old" in last_run(conn)["error"]
    assert db.load_state(conn, "acc-black") is None


def test_interrupted_history_resumes_from_the_saved_window(conn):
    transactions = [make_tx(f"tx-{i}", NOW - i * WINDOW_S - DAY_S) for i in range(5)]
    source = FakeSource([BLACK], {"acc-black": transactions})
    source.interrupt_after = 3
    with pytest.raises(KeyboardInterrupt):
        sync(conn, source)
    assert last_run(conn)["status"] == "interrupted"
    assert last_run(conn)["inserted"] == 3
    assert stored_ids(conn) == {"tx-0", "tx-1", "tx-2"}

    source.interrupt_after = None
    source.calls.clear()
    later = NOW + 5 * DAY_S
    assert sync(conn, source, now=later)

    assert source.calls[0] == ("acc-black", NOW - OVERLAP_S, later)
    assert source.calls[1] == ("acc-black", NOW - 4 * WINDOW_S, NOW - 3 * WINDOW_S)
    assert stored_ids(conn) == {tx["id"] for tx in transactions}


def test_empty_window_count_survives_an_interruption(conn):
    source = FakeSource([BLACK], {"acc-black": [make_tx("recent", NOW - DAY_S)]})
    source.interrupt_after = 3
    with pytest.raises(KeyboardInterrupt):
        sync(conn, source)
    source.interrupt_after = None

    assert sync(conn, source, now=NOW + 600)

    catch_up_calls = 1
    assert len(source.calls) == 1 + MAX_EMPTY_WINDOWS + catch_up_calls


def test_later_run_reads_only_the_overlap(conn):
    source = FakeSource([BLACK], {"acc-black": [make_tx("first", NOW - DAY_S)]})
    sync(conn, source)
    source.calls.clear()
    source.transactions["acc-black"].append(make_tx("second", NOW + 300))

    assert sync(conn, source, now=NOW + 600)

    assert source.calls == [("acc-black", NOW - OVERLAP_S, NOW + 600)]
    assert stored_ids(conn) == {"first", "second"}
    run = last_run(conn)
    assert (run["fetched"], run["inserted"], run["updated"]) == (2, 1, 0)


def test_long_pause_is_caught_up_in_several_windows(conn):
    source = FakeSource([BLACK], {})
    sync(conn, source)
    source.calls.clear()
    later = NOW + 70 * DAY_S
    source.transactions["acc-black"] = [make_tx("mid-pause", NOW + 35 * DAY_S)]

    assert sync(conn, source, now=later)

    assert len(source.calls) == 3
    assert source.calls[-1][2] == later
    assert all(to_ts - from_ts <= API_MAX_WINDOW_S for _, from_ts, to_ts in source.calls)
    assert stored_ids(conn) == {"mid-pause"}


def test_settled_hold_updates_the_stored_transaction(conn, monkeypatch):
    held = make_tx("tx", NOW - DAY_S, amount=-10_000, hold=True)
    source = FakeSource([BLACK], {"acc-black": [held]})
    monkeypatch.setattr(db, "utc_now", lambda: "2025-06-15T10:00:00+00:00")
    sync(conn, source)

    source.transactions["acc-black"] = [held | {"hold": False, "amount": -9_500}]
    monkeypatch.setattr(db, "utc_now", lambda: "2025-06-15T11:00:00+00:00")
    sync(conn, source, now=NOW + 600)

    rows = conn.execute("SELECT * FROM transactions").fetchall()
    assert len(rows) == 1
    assert (rows[0]["hold"], rows[0]["amount"]) == (0, -9_500)
    assert rows[0]["first_seen"] == "2025-06-15T10:00:00+00:00"
    assert rows[0]["updated_at"] == "2025-06-15T11:00:00+00:00"
    assert (last_run(conn)["inserted"], last_run(conn)["updated"]) == (0, 1)


def test_missing_optional_fields_are_accepted(conn):
    source = FakeSource([BLACK], {"acc-black": [{"id": "bare", "time": NOW - 1, "amount": -100}]})

    assert sync(conn, source)

    row = conn.execute("SELECT * FROM v_transactions").fetchone()
    assert (row["merchant"], row["mcc"], row["category"]) == ("", None, "other")


def test_invalid_rules_fail_the_run_with_a_message(conn, tmp_path):
    rules_path = tmp_path / "rules.toml"
    rules_path.write_text('[[rules]]\ncontains = "Shop"\ncategory = "no_such_category"\n', encoding="utf-8")

    assert not sync(conn, FakeSource([BLACK], {}), rules_path=rules_path)

    assert "no_such_category" in last_run(conn)["error"]
