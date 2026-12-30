import sqlite3
from contextlib import closing

import pytest

from src.database import initialize


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "test.sqlite3"
    initialize(path)
    with closing(sqlite3.connect(path)) as connection:
        yield connection


def test_keys_and_indexes(db):
    for table, key in [("orders", "order_id"), ("tracking_events", "event_id"),
                       ("invoices", "invoice_id"), ("quarantine", "quarantine_id")]:
        assert [r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[5]] == [key]
    for index, columns in [("events_by_order_time", ["order_id", "event_timestamp"]),
                           ("invoices_by_order_shipment", ["order_id", "shipment_id"])]:
        assert [r[2] for r in db.execute(f"PRAGMA index_info({index})")] == columns


def test_orphans_and_late_order(db):
    db.execute("PRAGMA foreign_keys=ON")
    event = """INSERT INTO tracking_events VALUES
        (?, 'O1', 'Lake', 'PickedUp', '2026-11-01T10:00:00Z', '2026-11-01T11:00:00Z', '{}')"""
    db.execute(event, ("E1",))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(event, ("E1",))
    db.executemany("""INSERT INTO invoices VALUES
        (?, 'O1', 'S1', 'Lake', 1234, 0, '2026-11-02', '{}')""", [("I1",), ("I2",)])
    query = """SELECT orders.order_id FROM tracking_events
        JOIN invoices USING(order_id) LEFT JOIN orders USING(order_id)"""
    assert db.execute(query).fetchall() == [(None,), (None,)]
    db.execute("""INSERT INTO orders VALUES
        ('O1','S1','Lake','C1','Standard','2026-11-01T08:00:00Z',
         '2026-11-04T08:00:00Z',10000,1234,'InTransit','{}')""")
    assert db.execute(query).fetchall() == [("O1",), ("O1",)]


@pytest.mark.parametrize("amount", [-1, 1.25, "unknown", None])
def test_invalid_cents(db, amount):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("""INSERT INTO invoices VALUES
            ('I1','O1','S1','Lake',?,0,'2026-11-02','{}')""", (amount,))


def test_quarantine_and_reinitialization(tmp_path):
    path = tmp_path / "replay.sqlite3"
    initialize(path)
    insert = "INSERT INTO quarantine(source, raw_payload, reason) VALUES ('tracking', '{', ?)"
    with closing(sqlite3.connect(path)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, (" ",))
        db.execute(insert, ("Incomplete JSON",))
        db.commit()
    initialize(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT record_id, raw_payload, reason FROM quarantine").fetchall() == [
            (None, "{", "Incomplete JSON")]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, ("Incomplete JSON",))


def test_unknown_version(db):
    db.execute("PRAGMA user_version=99")
    with pytest.raises(ValueError, match="Unsupported"):
        initialize(db.execute("PRAGMA database_list").fetchone()[2])


def test_upgrade_from_version_one_keeps_every_row(tmp_path):
    from src.ingestion import ingest
    from src.reconciliation import load

    path = tmp_path / "old.db"
    ingest(path=path)
    tables = ("orders", "tracking_events", "invoices", "quarantine")

    def rows():
        with closing(sqlite3.connect(path)) as db:
            return [db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables]

    before = rows()
    with closing(sqlite3.connect(path)) as db:
        db.executescript("DROP TABLE quarantine_resolutions; PRAGMA user_version = 1;")
    with pytest.raises(ValueError, match="needs an upgrade"):
        load(path)
    initialize(path)
    initialize(path)
    assert rows() == before
    assert load(path)["quarantined"] == 3
