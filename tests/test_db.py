from conftest import BLACK, make_tx

from finance_tracker import db


def test_database_without_cancellations_is_upgraded_in_place(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = db.connect(path)
    db.upsert_account(conn, BLACK)
    db.upsert_transaction(conn, BLACK["id"], make_tx("tx"))
    conn.commit()
    conn.executescript("""
        DROP VIEW v_spending;
        DROP VIEW v_transactions;
        ALTER TABLE transactions DROP COLUMN is_cancelled;
        CREATE VIEW v_transactions AS SELECT id FROM transactions;
        CREATE VIEW v_spending AS SELECT id FROM v_transactions;
    """)
    conn.close()

    conn = db.connect(path)

    assert conn.execute("SELECT is_cancelled FROM v_transactions").fetchone()["is_cancelled"] == 0
    assert conn.execute("SELECT merchant FROM v_spending").fetchone()["merchant"] == "Corner Shop"
    conn.close()
