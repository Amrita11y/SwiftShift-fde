import sqlite3
from contextlib import closing

import pytest

from src.database import connect, initialize


def test_resolution_requires_existing_quarantine(tmp_path):
    path = tmp_path / "resolution.db"
    initialize(path)
    insert = "INSERT OR IGNORE INTO quarantine_resolutions(quarantine_id) VALUES (1)"
    with closing(connect(path)) as db, db:
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(insert)
        db.execute("INSERT INTO quarantine(source, raw_payload, reason) VALUES ('orders', '{}', 'missing ID')")
        db.execute(insert)
    with closing(connect(path)) as db:
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert db.execute("SELECT quarantine_id FROM quarantine_resolutions").fetchall() == [(1,)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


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


ROWS = {
    "orders": ("O1", "S1", "Lake", "C1", "Standard", "2026-11-01T08:00:00Z", "2026-11-04T08:00:00Z",
               10000, 1234, "InTransit", "{}"),
    "tracking_events": ("E1", "O1", "Lake", "PickedUp", "2026-11-01T10:00:00Z", "2026-11-01T11:00:00Z", "{}"),
    "invoices": ("I1", "O1", "S1", "Lake", 1234, 0, "2026-11-02", "{}"),
    "quarantine": (1, "orders", "O1", "{", "Incomplete JSON", "2026-12-01T00:00:00.000Z"),
    "quarantine_resolutions": (1, "2026-12-01T00:00:00.000Z"),
}


@pytest.mark.parametrize("table", ROWS)
def test_every_column_rejects_other_types(db, table):
    """The schema must stay type safe without STRICT, which older hosts cannot read."""
    assert "STRICT" not in db.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
    row = ROWS[table]
    insert = f"INSERT INTO {table} VALUES ({', '.join('?' * len(row))})"
    columns = [(r[1], r[2]) for r in db.execute(f"PRAGMA table_info({table})")]
    assert len(columns) == len(row)
    for index, (name, kind) in enumerate(columns):
        # A row ID fills itself in when it is empty, and an unreadable record may have no ID.
        optional = kind == "INTEGER" and index == 0 or name == "record_id"
        wrong = [b"1", *([1.25, "unknown"] if kind == "INTEGER" else []), *([] if optional else [None])]
        for value in wrong:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(insert, (*row[:index], value, *row[index + 1:]))
    db.execute(insert, row)
    assert db.execute(f"SELECT * FROM {table}").fetchall() == [row]


def test_database_with_strict_tables_still_works(tmp_path):
    """Databases created before the portable schema keep loading without a rebuild."""
    from src.database import SCHEMA, VERSION
    from src.ingestion import ingest
    from src.reconciliation import load, summary

    if sqlite3.sqlite_version_info < (3, 37):
        pytest.skip("This SQLite cannot create STRICT tables")
    path = tmp_path / "strict.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA.read_text(encoding="utf-8").replace("\n);", "\n) STRICT;")
                         + f"PRAGMA user_version = {VERSION};")
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE sql LIKE '%STRICT'").fetchone() == (5,)
    first = ingest(path=path)
    assert [counts["inserted"] for counts in first.values()] == [179, 711, 186]
    assert not any(counts["inserted"] for counts in ingest(path=path).values())
    assert summary(load(path))["total_cents"] == 84500 and load(path)["quarantined"] == 3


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
