"""Part C text is compared with values read straight from SQLite, not from the report."""
import re
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import datetime

import pytest
from streamlit.testing.v1 import AppTest

from src.database import initialize
from src.diagnosis import diagnose, linked, ranked, top_three
from src.email_generator import documents, drafts, export, plain_time
from src.generate_data import generate
from src.ingestion import ingest
from src.reconciliation import load

IDS = r"\b[OSI]\d{3}\b"
EVENTS = r"\bE\d{3}-\d\b"
MONEY = r"\$[\d,]+\.\d{2}"
ISO = r"\d{4}-\d\d-\d\dT[\d:]+Z"
CUTOFF = "1 Dec 2026, 00:00 UTC"
PLAIN = r"\d{1,2} [A-Z][a-z]{2} \d{4}, \d\d:\d\d UTC"


@pytest.fixture
def database(tmp_path):
    generate(tmp_path)
    path = tmp_path / "part_c.db"
    ingest(tmp_path, path)
    return path


def query(path, sql, *args):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql, args).fetchall()


def dollars(cents):
    return f"${cents / 100:,.2f}"


def test_top_three_match_database(database):
    # Late days are recalculated in SQL from promises and first delivery scans.
    expected = query(database, """
        WITH late AS (
          SELECT o.*, (julianday(coalesce(
            (SELECT min(event_timestamp) FROM tracking_events t
             WHERE t.order_id=o.order_id AND status='Delivered'), '2026-12-01T00:00:00Z'))
            - julianday(promised_at)) AS days
          FROM orders o WHERE order_status != 'Cancelled')
        SELECT order_id, shipment_id, carrier, promised_at, contracted_rate_usd_cents,
          (CAST(round(days, 6) AS INTEGER) + (round(days, 6) > CAST(round(days, 6) AS INTEGER)))
            * iif(customer_tier='Enterprise', 10000, 3000) AS cents
        FROM late WHERE days > 0 ORDER BY cents DESC, order_id LIMIT 3""")
    cases = top_three(load(database))
    assert [c["id"] for c in cases] == [f"SLA:{row[0]}" for row in expected]
    for case, (oid, sid, carrier, due, rate, cents) in zip(cases, expected, strict=True):
        text = case["diagnosis"]
        bills = query(database, "SELECT invoice_id, invoiced_amount_usd_cents FROM invoices WHERE order_id=?", oid)
        scans = query(database, "SELECT event_id, event_timestamp FROM tracking_events WHERE order_id=?", oid)
        assert case["amount"] == dollars(cents)
        assert set(re.findall(IDS, text)) == {oid, sid, *(b[0] for b in bills)}
        assert set(re.findall(MONEY, text)) == {dollars(rate), *(dollars(b[1]) for b in bills)}
        assert f"Contracted rate {dollars(rate)}." in text
        assert carrier in text and f"due by {plain_time(due)}" in text
        cited = re.findall(EVENTS, text)
        assert cited and set(cited) <= {s[0] for s in scans}
        for event_id, when in scans:
            assert (event_id in text) == (plain_time(when) in text)
        assert set(re.findall(PLAIN, text)) <= {plain_time(due), CUTOFF, *(plain_time(s[1]) for s in scans)}
        assert not re.search(ISO, text)


def test_overdue_case_reports_the_stall(database):
    last = query(database, "SELECT max(event_timestamp) FROM tracking_events WHERE order_id='O080'")[0][0]
    hours = (datetime(2026, 12, 1) - datetime.fromisoformat(last).replace(tzinfo=None)).total_seconds() / 3600
    text = next(c for c in top_three(load(database)) if c["id"] == "SLA:O080")["diagnosis"]
    assert f"{hours:.0f} hours before this report, so the shipment is also stalled" in text


def test_carrier_dispute_matches_database(database):
    ref, body = drafts(load(database))["carrier_dispute"]
    invoice = ref.split(":")[1]
    oid, sid, carrier, rate, amount, date = query(database, """
        SELECT order_id, o.shipment_id, i.carrier, contracted_rate_usd_cents, invoiced_amount_usd_cents, invoice_date
        FROM invoices i JOIN orders o USING(order_id) WHERE invoice_id=?""", invoice)[0]
    first, first_amount = query(database, """
        SELECT invoice_id, invoiced_amount_usd_cents FROM invoices
        WHERE shipment_id=? AND invoice_id != ?""", sid, invoice)[0]
    assert f"Hello {carrier} Billing Team" in body
    assert f"disputing {dollars(amount)} on invoice {invoice}, dated {date}, for order {oid} and shipment {sid}" in body
    assert f"agreed rate is {dollars(rate)} and the invoice lists {dollars(amount)}" in body
    assert f"Invoice {first} dated" in body and f"already bills {dollars(first_amount)}" in body
    assert set(re.findall(IDS, body)) == {oid, sid, invoice, first}
    assert set(re.findall(MONEY, body)) == {dollars(v) for v in (rate, amount, first_amount)}


def test_customer_update_matches_database(database):
    ref, body = drafts(load(database))["customer_update"]
    oid = ref.split(":")[1]
    sid, due = query(database, "SELECT shipment_id, promised_at FROM orders WHERE order_id=?", oid)[0]
    carrier, status, when = query(database, """SELECT carrier, status, event_timestamp FROM tracking_events
        WHERE order_id=? ORDER BY event_timestamp DESC LIMIT 1""", oid)[0]
    assert status == "InTransit"
    assert f"promised time of {plain_time(due)}" in body
    assert f"last update from {carrier} at {plain_time(when)} showed shipment {sid} in transit" in body
    assert set(re.findall(IDS, body)) == {oid, sid}
    assert set(re.findall(PLAIN, body)) == {plain_time(due), plain_time(when), CUTOFF}
    assert "$" not in body and not re.search(ISO, body)


def test_plain_time_keeps_seconds():
    assert plain_time("2026-11-30T11:00:00Z") == "30 Nov 2026, 11:00 UTC"
    assert plain_time("2026-11-03T04:05:06Z") == "3 Nov 2026, 04:05:06 UTC"


@pytest.mark.parametrize("name, old, new", [
    ("carrier_dispute.md", "I213", "I215"),
    ("carrier_dispute.md", "$72.00", "$73.00"),
    ("customer_update.md", "11:00 UTC", "12:00 UTC"),
    ("diagnoses.md", "O035", "O105"),
])
def test_altered_document_is_rejected(database, tmp_path, name, old, new):
    report, folder = load(database), tmp_path / "out"
    export(report, folder)
    export(report, folder, check=True)
    path = folder / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    with pytest.raises(ValueError, match="changed document"):
        export(report, folder, check=True)


def test_swapped_or_missing_evidence_is_rejected(database):
    report = load(database)
    item = next(i for i in ranked(report) if i["id"] == "REPEAT:I213")
    swapped = deepcopy(report)
    swapped["evidence"]["O013"]["invoices"] = report["evidence"]["O015"]["invoices"]
    with pytest.raises(ValueError, match="Cross-order"):
        linked(swapped, item)
    missing = deepcopy(report)
    missing["evidence"]["O013"]["invoices"] = []
    with pytest.raises(ValueError, match="Missing or ambiguous"):
        linked(missing, item)


def test_insufficient_data_creates_no_documents(tmp_path):
    path = tmp_path / "empty.db"
    initialize(path)
    report = load(path)
    assert drafts(report) == {"carrier_dispute": None, "customer_update": None}
    with pytest.raises(ValueError, match="Insufficient"):
        documents(report)


def test_dashboard_uses_the_same_text(database, monkeypatch):
    monkeypatch.setattr("src.database.DATABASE", database)
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    assert not app.exception
    report = load(database)
    # Streamlit trims the final newline when it displays code.
    assert {body.strip() for _, body in drafts(report).values()} <= {c.value.strip() for c in app.code}
    assert len(app.get("download_button")) == 2
    assert not any("send" in b.label.lower() for b in app.button)
    assert [c["id"] for c in top_three(report)] == [
        m.value.strip("*") for m in app.markdown if m.value.startswith("**SLA:")]


def test_durations_match_database(database):
    """Check stated hours for every SLA case, not only the top three."""
    report = load(database)
    checked = 0
    for item in ranked(report):
        if not item["id"].startswith("SLA:"):
            continue
        text = diagnose(report, item)["diagnosis"]
        delivered, hours = query(database, """
            SELECT delivered IS NOT NULL,
              (CAST(strftime('%s', coalesce(delivered, '2026-12-01T00:00:00Z')) AS INTEGER)
               - CAST(strftime('%s', promised_at) AS INTEGER)) / 3600
            FROM orders LEFT JOIN (SELECT order_id, min(event_timestamp) AS delivered FROM tracking_events
                                   WHERE status='Delivered' GROUP BY order_id) USING(order_id)
            WHERE order_id=?""", item["order_id"])[0]
        assert (f"was {hours} hours late." if delivered else f"had passed by {hours} hours with no") in text
        checked += 1
    assert checked == 7


@pytest.mark.parametrize("ref, detail", [
    ("RATE:I076", "The invoice exceeds our agreed rate by $12.00."),
    ("CANCEL:I091", "Our order record shows the shipment was cancelled."),
])
def test_other_dispute_types_state_the_right_amounts(database, ref, detail):
    report = load(database)
    report["findings"] = [f for f in report["findings"] if f["id"] == ref]
    rate, amount = query(database, """SELECT contracted_rate_usd_cents, invoiced_amount_usd_cents
        FROM invoices JOIN orders USING(order_id) WHERE invoice_id=?""", ref.split(":")[1])[0]
    found, body = drafts(report)["carrier_dispute"]
    assert found == ref and detail in body
    assert f"agreed rate is {dollars(rate)} and the invoice lists {dollars(amount)}." in body
    assert f"disputing {dollars(amount - rate if ref.startswith('RATE') else amount)} on" in body
