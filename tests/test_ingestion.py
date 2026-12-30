import csv
import json
import sqlite3
from contextlib import closing

import pytest

from src.database import initialize
from src.generate_data import generate
from src.ingestion import STAGE, ingest, prepare
from src.reconciliation import load, summary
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
    feed.write_text("not an array")
    with pytest.raises(ValueError, match="tracking: expected a JSON array"):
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


def reasons(path):
    with closing(sqlite3.connect(path)) as db:
        return {reason: (record_id, json.loads(raw)) for record_id, reason, raw in
                db.execute("SELECT record_id, reason, raw_payload FROM quarantine")}


def load_twice(folder):
    """Import, confirm a replay changes nothing, and return the first counts."""
    path = folder / "test.db"
    first = ingest(folder, path)
    before = snapshot(path)
    ingest(folder, path)
    assert snapshot(path) == before
    return first, reasons(path)


def test_excel_marker_is_ignored(tmp_path):
    generate(tmp_path)
    for name in ("orders.csv", "tracking.json", "invoices.csv"):
        feed = tmp_path / name
        feed.write_bytes(b"\xef\xbb\xbf" + feed.read_bytes())
    first, rejected = load_twice(tmp_path)
    assert [first[s]["inserted"] for s in ("orders", "tracking", "invoices")] == [179, 711, 186]
    assert len(rejected) == 3


def test_undecodable_byte_rejects_one_row(tmp_path):
    generate(tmp_path)
    feed = tmp_path / "orders.csv"
    lines = feed.read_bytes().split(b"\n")
    assert lines[20].startswith(b"O020,")
    lines[20] = lines[20].replace(b",C20,", b",C\xe920,")
    feed.write_bytes(b"\n".join(lines))
    first, rejected = load_twice(tmp_path)
    assert first["orders"] == {"inserted": 178, "duplicate": 1, "quarantined": 2}
    record_id, raw = rejected["record: text is not valid UTF-8"]
    assert record_id == "O020" and raw["customer_id"] == "C\udce920"


@pytest.mark.parametrize("field", ["event_id", "carrier"])
def test_broken_unicode_escape_rejects_one_event(tmp_path, field):
    generate(tmp_path)
    feed = tmp_path / "tracking.json"
    events = json.loads(feed.read_text())
    event = next(e for e in events if e["event_id"] == "E020-2")
    event[field] = "\ud800"
    feed.write_text(json.dumps(events))
    first, rejected = load_twice(tmp_path)
    assert first["tracking"] == {"inserted": 710, "duplicate": 1, "quarantined": 2}
    record_id, raw = rejected["record: text is not valid UTF-8"]
    assert record_id == (None if field == "event_id" else "E020-2") and raw == event


@pytest.mark.parametrize("later_quote", [False, True])
def test_unclosed_quote_rejects_one_line(tmp_path, later_quote):
    generate(tmp_path)
    feed = tmp_path / "invoices.csv"
    lines = feed.read_text().split("\n")
    lines[20] = '"' + lines[20]
    if later_quote:
        lines[30] = lines[30].replace("I030", '"I030"')
    feed.write_text("\n".join(lines), newline="\n")
    first, rejected = load_twice(tmp_path)
    assert first["invoices"] == {"inserted": 185, "quarantined": 2}
    reason, value = next((r, v) for r, v in rejected.items() if r.startswith("line 21: unreadable CSV"))
    assert value == (None, lines[20])


def test_quoted_line_breaks_still_load(tmp_path):
    generate(tmp_path)
    feed = tmp_path / "invoices.csv"
    lines = feed.read_text().split("\n")
    lines[20] = lines[20].replace("I020", '"I020\nB"')
    feed.write_text("\n".join(lines), newline="\n")
    first, _ = load_twice(tmp_path)
    assert first["invoices"] == {"inserted": 186, "quarantined": 1}


def test_cut_off_json_keeps_complete_events(tmp_path):
    generate(tmp_path)
    feed = tmp_path / "tracking.json"
    text = feed.read_text()
    feed.write_text(text[:-50], newline="\n")
    first, rejected = load_twice(tmp_path)
    assert first["tracking"] == {"inserted": 710, "duplicate": 1, "quarantined": 2}
    _, raw = next(v for r, v in rejected.items() if "unreadable JSON" in r)
    assert raw == text[text.rindex("{"):-50].strip()


def test_damaged_event_does_not_hide_its_neighbours(tmp_path):
    generate(tmp_path)
    feed = tmp_path / "tracking.json"
    text = feed.read_text()
    feed.write_text(text.replace('"event_id": "E020-2"', '"event_id": E020-2'))
    first, rejected = load_twice(tmp_path)
    assert first["tracking"] == {"inserted": 710, "duplicate": 1, "quarantined": 2}
    assert any("unreadable JSON" in r and "E020-2" in raw for r, (_, raw) in rejected.items())


def test_json_cut_between_events_is_reported(tmp_path):
    generate(tmp_path)
    feed = tmp_path / "tracking.json"
    text = feed.read_text()
    feed.write_text(text[:text.rindex("{")])
    first, rejected = load_twice(tmp_path)
    assert first["tracking"] == {"inserted": 710, "duplicate": 1, "quarantined": 2}
    assert "file: JSON array is not closed, later records may be missing" in rejected


def change_order(folder, order_id, **changes):
    feed = folder / "orders.csv"
    with feed.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        if row["order_id"] == order_id:
            row.update(changes)
    with feed.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def order(path, order_id):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return dict(db.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone())


def test_status_moves_forward_and_old_exports_do_not_undo_it(tmp_path):
    generate(tmp_path)
    path = tmp_path / "test.db"
    ingest(tmp_path, path)
    original = order(path, "O023")
    for status, outcome, stored in [("Delayed", "updated", "Delayed"), ("InTransit", "outdated", "Delayed"),
                                    ("Delivered", "updated", "Delivered"), ("InTransit", "outdated", "Delivered"),
                                    ("Pending", "outdated", "Delivered")]:
        change_order(tmp_path, "O023", order_status=status)
        assert ingest(tmp_path, path)["orders"] == {"duplicate": 179, outcome: 1, "already_quarantined": 1}
        current = order(path, "O023")
        assert current["order_status"] == json.loads(current["raw_payload"])["order_status"] == stored
    assert {k: v for k, v in current.items() if k not in ("order_status", "raw_payload")} == {
        k: v for k, v in original.items() if k not in ("order_status", "raw_payload")}
    assert len(snapshot(path)["quarantine"]) == 3


@pytest.mark.parametrize("order_id,changes,fields", [
    ("O020", {"order_status": "Cancelled"}, "order_status"),
    ("O023", {"order_status": "Delivered", "promised_at": "2026-12-20T00:00:00Z"}, "promised_at, order_status"),
    ("O023", {"contracted_rate": "99.00"}, "contracted_rate_usd_cents"),
])
def test_other_order_changes_stay_in_quarantine(tmp_path, order_id, changes, fields):
    generate(tmp_path)
    path = tmp_path / "test.db"
    ingest(tmp_path, path)
    before = order(path, order_id)
    change_order(tmp_path, order_id, **changes)
    assert ingest(tmp_path, path)["orders"]["quarantined"] == 1
    assert order(path, order_id) == before
    reason = next(r for r in reasons(path) if "conflicting" in r)
    assert set(reason.split(" differs in ")[1].split(", ")) == set(fields.split(", "))


def test_every_status_pair_only_moves_forward(tmp_path):
    from src.ingestion import store

    path = tmp_path / "test.db"
    initialize(path)
    generate(tmp_path)
    with (tmp_path / "orders.csv").open(newline="") as stream:
        base = next(csv.DictReader(stream))
    final = {"Delivered", "Cancelled"}
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        for before in STAGE:
            for after in STAGE:
                db.execute("DELETE FROM orders")
                db.execute("DELETE FROM quarantine")
                assert store(db, validate("orders", dict(base, order_status=before))) == "inserted"
                outcome = store(db, validate("orders", dict(base, order_status=after)))
                expected = ("duplicate" if before == after else "quarantined" if {before, after} == final
                            else "updated" if STAGE[after] > STAGE[before] else "outdated")
                assert outcome == expected, (before, after)
                stored = db.execute("SELECT order_status FROM orders").fetchone()[0]
                assert stored == (after if expected == "updated" else before)


def test_simultaneous_first_visits(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from src.reconciliation import load, summary

    for attempt in range(5):
        path, start = tmp_path / f"{attempt}.db", Barrier(6)

        def visit(_):
            start.wait()
            prepare(path)
            return summary(load(path))["total_cents"]

        with ThreadPoolExecutor(6) as pool:
            assert list(pool.map(visit, range(6))) == [84500] * 6


def test_first_visit_recovers_after_a_failed_load(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    with monkeypatch.context() as patch:
        patch.setattr("src.ingestion.store", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            prepare(path)
    prepare(path)
    assert [len(rows) for rows in snapshot(path).values()] == [179, 711, 186, 3]


def test_prepare_does_not_reload_an_existing_database(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    prepare(path)
    assert not any(snapshot(path).values())


def quarantine_state(path):
    """Return every entry, its resolution time and the IDs still open."""
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute("""SELECT q.*, resolved_at FROM quarantine q
                             LEFT JOIN quarantine_resolutions USING(quarantine_id)
                             ORDER BY quarantine_id""").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    return rows, [row[2] for row in rows if row[-1] is None]


def test_good_file_closes_renamed_column_rejections(tmp_path):
    generate(tmp_path)
    path = tmp_path / "test.db"
    ingest(tmp_path, path)
    healthy, report = snapshot(path), load(path)
    assert report["quarantined"] == 3 and summary(report)["total_cents"] == 84500
    feed = tmp_path / "orders.csv"
    good = feed.read_bytes()
    feed.write_bytes(good.replace(b"promised_at", b"promise_date", 1))
    assert ingest(tmp_path, path)["orders"] == {"quarantined": 180, "already_quarantined": 1}
    broken, still_open = quarantine_state(path)
    assert len(still_open) == 183 and load(path)["findings"] == report["findings"]

    feed.write_bytes(good)
    assert ingest(tmp_path, path)["orders"] == {"duplicate": 180, "already_quarantined": 1}
    recovered, still_open = quarantine_state(path)
    # O010 has never loaded, so both of its rejected versions wait for a correction.
    assert sorted(still_open) == ["E007-X", "I997", "O010", "O010"]
    assert [row[:-1] for row in recovered] == [row[:-1] for row in broken]
    after = snapshot(path)
    assert all(after[table] == healthy[table] for table in ("orders", "tracking_events", "invoices"))
    assert load(path)["findings"] == report["findings"]
    ingest(tmp_path, path)
    assert quarantine_state(path)[0] == recovered and snapshot(path) == after


def test_good_file_leaves_conflicts_and_fragments_open(tmp_path):
    generate(tmp_path)
    path = tmp_path / "test.db"
    ingest(tmp_path, path)
    orders, events = tmp_path / "orders.csv", tmp_path / "tracking.json"
    good_orders, good_events = orders.read_bytes(), events.read_bytes()
    change_order(tmp_path, "O020", contracted_rate="99.00")
    ingest(tmp_path, path)
    change_order(tmp_path, "O020", contracted_rate="unknown")
    events.write_bytes(good_events[:-50])
    ingest(tmp_path, path)
    assert quarantine_state(path)[1].count("O020") == 2

    orders.write_bytes(good_orders)
    events.write_bytes(good_events)
    ingest(tmp_path, path)
    rows, still_open = quarantine_state(path)
    assert sorted(still_open, key=str) == ["E007-X", "I997", None, "O010", "O020"]
    assert "conflicting" in next(r[4] for r in rows if r[2] == "O020" and r[-1] is None)
    ingest(tmp_path, path)
    assert quarantine_state(path)[0] == rows


@pytest.mark.parametrize("bad_first", [True, False])
def test_bad_copy_beside_a_good_one_stays_open(tmp_path, bad_first):
    generate(tmp_path)
    path = tmp_path / "test.db"
    feed = tmp_path / "tracking.json"
    good = json.loads(feed.read_text())[0]
    batch = [dict(good, event_timestamp="bad-time"), good]
    feed.write_text(json.dumps(batch if bad_first else batch[::-1]))
    for _ in range(2):
        ingest(tmp_path, path)
        assert good["event_id"] in quarantine_state(path)[1]
    feed.write_text(json.dumps([good]))
    ingest(tmp_path, path)
    assert good["event_id"] not in quarantine_state(path)[1]
