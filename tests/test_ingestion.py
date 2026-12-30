import csv
import json
import sqlite3
from contextlib import closing

import pytest

from src.database import initialize
from src.generate_data import generate
from src.ingestion import ingest
from src.validation import validate


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        return {table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in ("orders", "tracking_events", "invoices", "quarantine")}


def test_batch(tmp_path):
    path = tmp_path / "test.db"
    first = ingest(path=path)
    assert first == {
        "orders": {"inserted": 179, "duplicate": 1, "quarantined": 1},
        "tracking": {"inserted": 711, "duplicate": 1, "quarantined": 1},
        "invoices": {"inserted": 186, "quarantined": 1},
    }
    before = snapshot(path)
    assert {k: len(v) for k, v in before.items()} == {
        "orders": 179, "tracking_events": 711, "invoices": 186, "quarantine": 3}
    assert {r[2]: r[4] for r in before["quarantine"]} == {
        "O010": "carrier: required",
        "E007-X": "event_timestamp: unsupported timestamp 'bad-time'",
        "I997": "invoiced_amount: invalid decimal amount 'unknown'"}
    assert ("E999-1", "O999") in [r[:2] for r in before["tracking_events"]]
    assert ("I998", "O998") in [r[:2] for r in before["invoices"]]
    events = [r for r in before["tracking_events"] if r[1] == "O002"]
    assert events != sorted(events, key=lambda r: r[4])
    again = ingest(path=path)
    for source, counts in again.items():
        assert counts == {"duplicate": first[source].total() - 1, "already_quarantined": 1}
    assert snapshot(path) == before


def test_conflict_and_missing_id(tmp_path):
    generate(tmp_path)
    path = tmp_path / "test.db"
    feed = tmp_path / "tracking.json"
    event = json.loads(feed.read_text())[0]
    equivalent = dict(event, event_timestamp=event["event_timestamp"].replace("Z", "+00:00"))
    conflict = dict(event, carrier="Other")
    feed.write_text(json.dumps([event, {}, equivalent, conflict, dict(event, event_id="new")]))
    assert ingest(tmp_path, path)["tracking"] == {"inserted": 2, "duplicate": 1, "quarantined": 2}
    before = snapshot(path)
    assert json.loads(before["tracking_events"][0][-1]) == event
    rejected = {r[4]: json.loads(r[3]) for r in before["quarantine"]}
    assert rejected["event_id: required"] == {}
    assert rejected[f"event_id: conflicting {event['event_id']} differs in carrier"] == conflict
    ingest(tmp_path, path)
    assert snapshot(path) == before
    feed.write_text("[")
    with pytest.raises(json.JSONDecodeError):
        ingest(tmp_path, path)
    assert snapshot(path) == before


BILL = dict(invoice_id="a", order_id="b", shipment_id="c", carrier="d",
            currency="USD", invoice_date="2026/12/01", refund_claim="0", invoiced_amount="$1.005")


def test_money():
    assert validate("invoices", BILL).row["invoiced_amount_usd_cents"] == 101
    euro = dict(BILL, currency="EUR", invoiced_amount="1.00")
    assert validate("invoices", euro).row["invoiced_amount_usd_cents"] == 110


@pytest.mark.parametrize("changes", [
    {"invoice_date": "01/02/2026"}, {"currency": "XYZ"},
    *[{"invoiced_amount": v} for v in ("", "-1", "NaN", "Infinity")],
])
def test_bad_bill(changes):
    assert validate("invoices", BILL | changes).reason.startswith(next(iter(changes)) + ":")


def test_duplicate_csv_headers_abort_before_writing(tmp_path):
    generate(tmp_path)
    path = tmp_path / "test.db"
    (tmp_path / "invoices.csv").write_text("invoice_id,invoice_id\na,b\n")
    with pytest.raises(ValueError, match="invoices: missing or duplicate CSV headers"):
        ingest(tmp_path, path)
    assert not path.exists()


@pytest.mark.parametrize("source,key,field,changed", [
    ("orders", "order_id", "order_value", "order_value_usd_cents"),
    ("invoices", "invoice_id", "invoiced_amount", "invoiced_amount_usd_cents"),
])
def test_csv_conflict_after_first_import(tmp_path, source, key, field, changed):
    generate(tmp_path)
    path = tmp_path / "test.db"
    ingest(tmp_path, path)
    before = snapshot(path)
    feed = tmp_path / f"{source}.csv"
    with feed.open(newline="") as stream:
        incoming = next(csv.DictReader(stream))
    incoming[field] = "9999.99"
    with feed.open("a", newline="") as stream:
        csv.DictWriter(stream, fieldnames=list(incoming)).writerow(incoming)
    assert ingest(tmp_path, path)[source]["quarantined"] == 1
    after = snapshot(path)
    assert after[source] == before[source]
    assert after["quarantine"][:-1] == before["quarantine"]
    _, feed_name, record_id, raw, reason, _ = after["quarantine"][-1]
    assert (feed_name, record_id, json.loads(raw)) == (source, incoming[key], incoming)
    assert reason == f"{key}: conflicting {record_id} differs in {changed}"
    ingest(tmp_path, path)
    assert snapshot(path) == after


def test_final_feed_failure_rolls_back_whole_batch(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER fail_invoice BEFORE INSERT ON invoices
                      WHEN NEW.invoice_id='I002'
                      BEGIN SELECT RAISE(ABORT, 'invoice write failed'); END""")
    before = snapshot(path)
    with pytest.raises(sqlite3.IntegrityError, match="invoice write failed"):
        ingest(path=path)
    assert snapshot(path) == before
