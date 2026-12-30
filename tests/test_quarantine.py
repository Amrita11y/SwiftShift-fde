import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from src.check_data import inspect_feeds
from src.database import initialize
from src.quarantine import quarantine_invalid, save_rejection
from src.validation import validate


def test_seed_replay_keeps_every_column(tmp_path):
    path = tmp_path / "seed.db"
    assert quarantine_invalid(path=path) == {"quarantined": 3}
    query = "SELECT * FROM quarantine ORDER BY quarantine_id"
    with closing(sqlite3.connect(path)) as db:
        first = db.execute(query).fetchall()
        assert [(source, key, reason) for _, source, key, _, reason, _ in first] == [
            ("orders", "O010", "carrier: required"),
            ("tracking", "E007-X", "event_timestamp: unsupported timestamp 'bad-time'"),
            ("invoices", "I997", "invoiced_amount: invalid decimal amount 'unknown'"),
        ]
        expected = {r.record_id: r.raw_payload for _, rows in inspect_feeds() for r in rows if r.reason}
        for _, _, key, raw, _, stamp in first:
            assert raw == expected[key]
            assert datetime.fromisoformat(stamp).utcoffset() == timedelta(0)
        assert quarantine_invalid(path=path) == {"already_quarantined": 3}
        assert db.execute(query).fetchall() == first
        for table in ("orders", "tracking_events", "invoices"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_identity_is_source_and_payload(tmp_path):
    path = tmp_path / "identity.db"
    initialize(path)
    with closing(sqlite3.connect(path)) as db, db:
        missing = validate("tracking", {})
        assert save_rejection(db, missing) == "quarantined"
        assert save_rejection(db, missing) == "already_quarantined"
        assert save_rejection(db, validate("orders", {})) == "quarantined"
        for value in ("bad", "still bad"):
            item = validate("invoices", {"invoice_id": "I1", "invoiced_amount": value})
            assert save_rejection(db, item) == "quarantined"
        assert db.execute("SELECT count(*) FROM quarantine WHERE record_id IS NULL").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM quarantine WHERE record_id='I1'").fetchone() == (2,)


def test_valid_record_requires_explicit_conflict(tmp_path):
    path = tmp_path / "valid.db"
    initialize(path)
    valid = next(inspect_feeds())[1][0]
    with closing(sqlite3.connect(path)) as db, db:
        with pytest.raises(ValueError, match="requires a reason"):
            save_rejection(db, valid)
        assert save_rejection(db, valid, "order_id: conflict") == "quarantined"
        assert save_rejection(db, valid, "later explanation") == "already_quarantined"
        assert db.execute("SELECT reason FROM quarantine").fetchall() == [("order_id: conflict",)]


def test_batch_rolls_back_on_storage_error(tmp_path):
    path = tmp_path / "rollback.db"
    initialize(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON quarantine
                      WHEN NEW.source='tracking' BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="write failed"):
            quarantine_invalid(path=path)
        assert db.execute("SELECT count(*) FROM quarantine").fetchone() == (0,)


def test_corrected_record_resolves_its_entry(tmp_path):
    import csv

    from src.generate_data import generate
    from src.ingestion import ingest
    from src.reconciliation import load

    generate(tmp_path)
    path = tmp_path / "fixed.db"
    ingest(tmp_path, path)
    assert load(path)["quarantined"] == 3
    feed = tmp_path / "orders.csv"
    with feed.open(newline="") as stream:
        rows = list(csv.DictReader(stream))

    def save(carrier):
        next(r for r in rows if r["order_id"] == "O010")["carrier"] = carrier
        with feed.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        return ingest(tmp_path, path)["orders"]

    query = """SELECT record_id, resolved_at FROM quarantine
               LEFT JOIN quarantine_resolutions USING(quarantine_id) ORDER BY quarantine_id"""
    assert save("LakeFreight")["inserted"] == 1
    with closing(sqlite3.connect(path)) as db:
        state = db.execute(query).fetchall()
        assert [key for key, resolved in state if resolved] == ["O010"]
        assert len(state) == 3 and load(path)["quarantined"] == 2
        # Replays, including the original bad row, keep the entry resolved.
        save("LakeFreight")
        assert save("")["already_quarantined"] == 1
        assert db.execute(query).fetchall() == state
        # A conflict with the accepted record is a new open entry.
        assert save("Other")["quarantined"] == 1
    assert load(path)["quarantined"] == 3
