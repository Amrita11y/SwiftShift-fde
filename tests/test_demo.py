"""Corrections and simulations change one visitor's private copy, never the shared database."""
import csv
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from streamlit.testing.v1 import AppTest

from src.database import connect
from src.demo import FIELDS, MAX_BATCHES, Demo, editable, replay
from src.generate_data import DATA, generate
from src.ingestion import ingest
from src.reconciliation import BILL, load, summary

BASELINE = (84500, 24, 7, 178, 9, 3)
AFTER_ONE = (105500, 28, 8, 180, 11, 7)
KPIS = ["$845.00", "3.93%", "$323.00", "3"]
VALID = {1: {"carrier": "LakeFreight"}, 2: {"event_timestamp": "2026-11-20T18:00:00Z"}, 3: {"invoiced_amount": "34.00"}}


@pytest.fixture
def shared(tmp_path):
    generate(tmp_path)
    path = tmp_path / "shared.db"
    ingest(tmp_path, path)
    return path


@pytest.fixture
def demo(shared):
    copy = Demo(shared)
    yield copy
    copy.close()


def figures(path):
    report = load(path)
    s = summary(report)
    return (s["total_cents"], len(report["findings"]), s["breaches"], s["eligible"],
            sum(f["category"] == BILL for f in report["findings"]), s["quarantined"])


def dump(path):
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def query(path, sql, *args):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql, args).fetchall()


def correct(path, number, **changes):
    source, raw = query(path, "SELECT source, raw_payload FROM quarantine WHERE quarantine_id=?", number)[0]
    return replay(path, number, {**editable(source, raw)[0], **changes})


def healthy(path):
    with closing(connect(path)) as db:
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_fields_match_the_feed_files():
    for source in ("orders", "invoices"):
        with (DATA / f"{source}.csv").open(encoding="utf-8", newline="") as file:
            assert tuple(next(csv.reader(file))) == FIELDS[source]
    assert set(json.loads((DATA / "tracking.json").read_text(encoding="utf-8"))[0]) == set(FIELDS["tracking"])


@pytest.mark.parametrize("number, table, key, ref, expected", [
    # The order explains one invoice ($23.00) and its tracking, so both findings close.
    (1, "orders", "order_id", "O010", (82200, 22, 7, 179, 9, 2)),
    (2, "tracking_events", "event_id", "E007-X", (84500, 24, 7, 178, 9, 2)),
    # I997 bills shipment S008 a second time.
    (3, "invoices", "invoice_id", "I997", (87900, 25, 7, 178, 10, 2)),
])
def test_valid_correction_loads_once(demo, number, table, key, ref, expected):
    before = query(demo.path, "SELECT * FROM quarantine")
    accepted, message = correct(demo.path, number, **VALID[number])
    assert accepted and message == "Corrected record loaded."
    assert figures(demo.path) == expected
    assert query(demo.path, "SELECT * FROM quarantine") == before
    assert query(demo.path, "SELECT quarantine_id FROM quarantine_resolutions") == [(number,)]
    state = dump(demo.path)
    assert correct(demo.path, number, **VALID[number]) == (
        False, "This record is already resolved. Nothing was changed.")
    assert dump(demo.path) == state
    assert query(demo.path, f"SELECT count(*) FROM {table} WHERE {key}=?", ref) == [(1,)]
    healthy(demo.path)


@pytest.mark.parametrize("number, changes, reason", [
    (1, {}, "carrier: required"),
    (1, {"carrier": "LakeFreight", "order_value": "-1"}, "order_value: negative amount"),
    (1, {"carrier": "LakeFreight", "promised_at": "2026-10-01T00:00:00Z"}, "promised_at: precedes order_date"),
    (1, {"carrier": "LakeFreight", "customer_tier": "Gold"}, "customer_tier: unsupported value 'Gold'"),
    (2, {"event_timestamp": "2026-02-30T00:00:00Z"},
     "event_timestamp: invalid calendar date or time '2026-02-30T00:00:00Z'"),
    (3, {"invoiced_amount": "1e3"}, "invoiced_amount: invalid decimal amount '1e3'"),
    # A known ID cannot be swapped, even for a copy of a record that is already loaded.
    (3, {"invoiced_amount": "34.00", "invoice_id": "I008"}, "invoice_id: must stay I997"),
    (3, {"invoiced_amount": "34.00", "invoice_id": ""}, "invoice_id: required"),
])
def test_invalid_correction_changes_nothing(demo, number, changes, reason):
    state = dump(demo.path)
    assert correct(demo.path, number, **changes) == (False, reason)
    assert dump(demo.path) == state


def test_unknown_record_is_refused(demo):
    assert replay(demo.path, 99, {}) == (False, "This quarantined record does not exist.")


def test_missing_id_cannot_replace_an_accepted_record(demo):
    demo.simulate()
    number, = query(demo.path, "SELECT quarantine_id FROM quarantine WHERE source='orders' AND record_id IS NULL")[0]
    state = dump(demo.path)
    accepted, message = correct(demo.path, number, order_id="O001")
    assert not accepted and message.startswith("order_id: conflicting O001 differs in ")
    assert dump(demo.path) == state
    assert correct(demo.path, number, order_id="O1004")[0]
    assert query(demo.path, "SELECT carrier FROM orders WHERE order_id='O1004'") == [("PineParcel",)]


def test_conflict_can_be_corrected_with_a_new_id(shared, tmp_path):
    feed = tmp_path / "invoices.csv"
    text = feed.read_text(encoding="utf-8")
    feed.write_text(text + "I001,O001,S001,LakeFreight,99.00,USD,2026-11-23,0.00\n", encoding="utf-8")
    ingest(tmp_path, shared)
    accepted_row = query(shared, "SELECT * FROM invoices WHERE invoice_id='I001'")
    number, = query(shared, "SELECT quarantine_id FROM quarantine WHERE record_id='I001'")[0]
    assert correct(shared, number)[1].startswith("invoice_id: conflicting I001 differs in ")
    assert correct(shared, number, invoice_id="I501")[0]
    assert query(shared, "SELECT * FROM invoices WHERE invoice_id='I001'") == accepted_row
    assert query(shared, "SELECT invoiced_amount_usd_cents FROM invoices WHERE invoice_id='I501'") == [(9900,)]


def test_renamed_column_can_be_completed(demo):
    demo.simulate()
    number, raw, reason = query(
        demo.path, "SELECT quarantine_id, raw_payload, reason FROM quarantine WHERE record_id='O1003'")[0]
    known, unknown = editable("orders", raw)
    assert reason == "promised_at: required"
    assert known["promised_at"] == "" and unknown == {"promise_date": "2026-12-03T09:00:00Z"}
    assert correct(demo.path, number, promised_at=unknown["promise_date"])[0]
    # Its $55.00 invoice now has an order.
    assert figures(demo.path) == (100000, 27, 8, 181, 11, 6)


@pytest.mark.parametrize("raw", ['"broken , line"', "[1]", "null", '{"carrier":"\\udc80"}', '{"null":["x"]}'])
def test_damaged_input_can_still_be_shown(raw):
    known, unknown = editable("orders", raw)
    assert set(known) == set(FIELDS["orders"])
    "".join([*known.values(), *unknown, *unknown.values()]).encode("utf-8")


def test_simulation_reports_each_outcome(demo, shared):
    original = dump(shared)
    assert demo.simulate() == {"orders": {"inserted": 2, "quarantined": 2},
                               "tracking": {"inserted": 3, "duplicate": 1, "quarantined": 2},
                               "invoices": {"inserted": 4, "duplicate": 1}}
    assert figures(demo.path) == AFTER_ONE
    assert {r[0] for r in query(demo.path, "SELECT reason FROM quarantine WHERE quarantine_id > 3")} == {
        "order_id: required", "promised_at: required",
        "event_timestamp: invalid calendar date or time '2026-11-31T25:61:00Z'"}
    new = {f["id"]: f["cents"] for f in load(demo.path)["findings"]}.items() - {
        f["id"]: f["cents"] for f in load(shared)["findings"]}.items()
    assert new == {("SLA:O1001", 10000), ("RATE:I1001", 1500), ("REPEAT:I1004", 4000), ("UNKNOWN:I1003", 5500)}
    assert dump(shared) == original
    healthy(demo.path)


def test_repeated_simulation_adds_new_records_up_to_the_limit(demo):
    for number in range(1, MAX_BATCHES + 1):
        demo.simulate()
        assert figures(demo.path) == tuple(b + number * (a - b) for a, b in zip(AFTER_ONE, BASELINE))
    state = dump(demo.path)
    with pytest.raises(ValueError, match="Reset the demo"):
        demo.simulate()
    assert dump(demo.path) == state


def test_visitors_have_separate_copies(shared):
    digest = hashlib.sha256(shared.read_bytes()).hexdigest()
    visitors = [Demo(shared) for _ in range(6)]

    def use(index):
        copy = visitors[index]
        for _ in range(index % 3):
            copy.simulate()
        if index >= 3:
            assert correct(copy.path, 1, **VALID[1])[0]
        return figures(copy.path)

    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(use, range(6)))
    for index, result in enumerate(results):
        fixed = (-2300, -2, 0, 1, 0, -1) if index >= 3 else (0,) * 6
        assert result == tuple(b + index % 3 * (a - b) + f for a, b, f in zip(AFTER_ONE, BASELINE, fixed))
    assert len({v.path for v in visitors}) == 6
    for visitor in visitors:
        visitor.close()
        assert not visitor.path.parent.exists()
    assert figures(shared) == BASELINE
    assert hashlib.sha256(shared.read_bytes()).hexdigest() == digest


def test_copy_is_deleted_when_the_session_ends(shared):
    copy = Demo(shared)
    folder = copy.path.parent
    del copy
    assert not folder.exists()


# Dashboard behaviour

@pytest.fixture
def visit(shared, monkeypatch):
    monkeypatch.setattr("src.database.DATABASE", shared)
    return lambda: AppTest.from_file("../app.py", default_timeout=30).run()


def kpis(app):
    assert not app.exception
    return [m.value for m in app.metric]


def press(app, label, index=0):
    [b for b in app.button if b.label == label][index].click().run()


def test_dashboard_simulates_and_resets(visit, shared):
    original = dump(shared)
    one, two = visit(), visit()
    assert next(b for b in one.button if b.label == "Reset Demo").disabled
    press(one, "Simulate Dirty Feed")
    assert kpis(one) == ["$1,055.00", "4.44%", "$378.00", "7"]
    assert len(one.selectbox(key="case").options) == 28
    two.run()
    assert kpis(two) == KPIS and len(two.selectbox(key="case").options) == 24
    folder = one.session_state["demo"].path.parent
    press(one, "Reset Demo")
    assert kpis(one) == KPIS and len(one.selectbox(key="case").options) == 24
    assert "demo" not in one.session_state and not folder.exists()
    for _ in range(MAX_BATCHES):
        press(one, "Simulate Dirty Feed")
    assert kpis(one)[0] == "$1,475.00"
    assert next(b for b in one.button if b.label == "Simulate Dirty Feed").disabled
    press(one, "Reset Demo")
    assert kpis(one) == KPIS
    assert dump(shared) == original


def test_dashboard_correction_updates_only_this_visitor(visit, shared):
    original = dump(shared)
    one, two = visit(), visit()
    press(one, "Validate & Replay")
    assert kpis(one) == KPIS
    assert [e.value for e in one.error] == ["Not loaded. carrier: required"]
    one.text_input(key="fix_0_1_carrier").set_value("LakeFreight")
    press(one, "Validate & Replay")
    assert kpis(one) == ["$822.00", "3.91%", "$323.00", "2"]
    assert not one.error
    assert r"\$845.00 → \$822.00. Exceptions 24 → 22." in one.success[0].value
    assert any(e.label == "orders · O010 · Resolved" for e in one.expander)
    assert len([b for b in one.button if b.label == "Validate & Replay"]) == 2
    two.run()
    assert kpis(two) == KPIS
    press(one, "Reset Demo")
    assert kpis(one) == KPIS
    assert one.text_input(key="fix_1_1_carrier").value == ""
    assert dump(shared) == original


@pytest.mark.parametrize("action", [None, "Simulate Dirty Feed", "Validate & Replay"])
def test_dashboard_recovers_if_the_copy_disappears(visit, action):
    app = visit()
    app.text_input(key="fix_0_1_carrier").set_value("LakeFreight")
    press(app, "Validate & Replay")
    press(app, "Simulate Dirty Feed")
    assert app.success and any("Batch 1" in m.value for m in app.markdown)
    app.session_state["demo"].close()
    if action:
        press(app, action)
    else:
        app.run()
    assert kpis(app) == KPIS
    assert len(app.selectbox(key="case").options) == 24
    assert any("session expired" in m.value for m in app.info)
    assert not app.success and not app.error
    assert not any("Batch " in m.value for m in app.markdown)
    assert all(key not in app.session_state for key in ("demo", "feed_results", "fix_notice"))
    assert app.text_input(key="fix_1_1_carrier").value == ""


def test_malformed_json_editor_and_replay(shared, visit):
    raw = '{"order_id":'
    with closing(connect(shared)) as db, db:
        db.execute("UPDATE quarantine SET raw_payload=? WHERE quarantine_id=1", (raw,))
    assert editable("orders", raw) == (dict.fromkeys(FIELDS["orders"], ""), None)
    app = visit()
    assert kpis(app) == KPIS
    assert any("invalid JSON" in w.value for w in app.warning)
    assert any(c.value == raw for c in app.code)
    assert all(app.text_input(key=f"fix_0_1_{key}").value == "" for key in FIELDS["orders"])
    press(app, "Validate & Replay")
    assert app.error and kpis(app) == KPIS
    with (DATA / "orders.csv").open(encoding="utf-8-sig") as file:
        order = next(r for r in csv.DictReader(file) if r["order_id"] == "O010")
    for key, value in dict(order, carrier="LakeFreight").items():
        app.text_input(key=f"fix_0_1_{key}").set_value(value)
    press(app, "Validate & Replay")
    assert kpis(app)[0] == "$822.00" and app.success
    assert any(c.value == raw for c in app.code)


@pytest.mark.parametrize("fail_at", [1, 2])
def test_failed_batch_preserves_history_and_retries(shared, visit, monkeypatch, fail_at):
    original = shared.read_bytes()
    app = visit()
    app.text_input(key="fix_0_1_carrier").set_value("LakeFreight")
    press(app, "Validate & Replay")
    press(app, "Simulate Dirty Feed")
    demo = app.session_state["demo"]
    before = dump(demo.path)
    previous = kpis(app)
    assert figures(demo.path) == (103200, 26, 8, 181, 11, 6)
    calls = []

    def interrupted(folder, path):
        calls.append(folder)
        if len(calls) == fail_at:
            raise sqlite3.OperationalError("interrupted import")
        return ingest(folder, path)

    with monkeypatch.context() as patch:
        patch.setattr("src.demo.ingest", interrupted)
        press(app, "Simulate Dirty Feed")
    assert len(calls) == fail_at and all(not f.parent.exists() for f in calls)
    assert kpis(app) == previous and any("retry" in e.value for e in app.error)
    assert demo.batches == 1 and dump(demo.path) == before
    assert shared.read_bytes() == original
    press(app, "Simulate Dirty Feed")
    assert not app.error and kpis(app) == ["$1,242.00", "4.92%", "$433.00", "10"]
    assert demo.batches == 2 and figures(demo.path) == (124200, 30, 9, 183, 13, 10)
    assert query(demo.path, "SELECT quarantine_id FROM quarantine_resolutions") == [(1,)]
    assert query(demo.path, "SELECT count(*) FROM invoices WHERE invoice_id='I2001'") == [(1,)]
    assert list(demo.path.parent.iterdir()) == [demo.path]
    healthy(demo.path)
    assert shared.read_bytes() == original
