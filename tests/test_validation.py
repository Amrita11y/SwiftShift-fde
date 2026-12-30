import json
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from src.check_data import inspect_feeds
from src.database import initialize
from src.validation import validate

BILL = dict(invoice_id=" I1 ", shipment_id="S1", order_id="O1", carrier="Lake",
            currency="usd", invoiced_amount="$1.005", refund_claim="0", invoice_date="2026/11/01")
EVENT = dict(event_id="E1", order_id="O1", carrier="Lake", status="intransit",
             event_timestamp="2026/11/02T01:00:00+05:30", received_at="2026-11-01T19:30:00")
ORDER = dict(order_id="O1", shipment_id="S1", carrier="Lake", customer_id="C1",
             customer_tier=" enterprise ", order_status="Cancelled", currency="USD",
             order_value="10", contracted_rate="4.50", order_date="2026/11/01T00:00:00Z",
             promised_at="2026-11-02T00:00:00Z")


def test_normalized_values_and_original():
    result = validate("invoices", BILL)
    assert result.row["invoice_date"] == "2026-11-01"
    assert result.row["invoice_id"] == "I1"
    assert result.row["invoiced_amount_usd_cents"] == 101
    assert json.loads(result.row["raw_payload"]) == BILL
    event = validate("tracking", EVENT).row
    assert event["event_timestamp"] == event["received_at"] == "2026-11-01T19:30:00Z"
    assert event["status"] == "InTransit"
    order = validate("orders", ORDER).row
    assert order["customer_tier"] == "Enterprise"
    assert order["contracted_rate_usd_cents"] == 450
    assert order["order_date"] == "2026-11-01T00:00:00Z"


def test_fx_round_only_after_conversion():
    result = validate("invoices", dict(BILL, currency="eur", invoiced_amount="€1.005", refund_claim="2"))
    assert result.usd_per_unit == Decimal("1.10")
    assert result.row["invoiced_amount_usd_cents"] == 111
    assert result.row["refund_claim_usd_cents"] == 220


@pytest.mark.parametrize("value", ["", None, "NaN", "Infinity", "-0.01", "1,23", "1e3",
                                   "€3", "92233720368547758.08", "unknown"])
def test_bad_amount(value):
    result = validate("invoices", dict(BILL, invoiced_amount=value))
    assert result.row is None and result.reason.startswith("invoiced_amount:")


@pytest.mark.parametrize("source,base,field,value", [
    ("orders", ORDER, "customer_tier", "VIP"),
    ("orders", ORDER, "order_status", "???"),
    ("orders", ORDER, "promised_at", "2026-10-31T23:59:59Z"),
    ("tracking", EVENT, "status", "Unknown"),
    ("tracking", EVENT, "event_timestamp", "2026-11-01T12:00:00+03:70"),
    ("tracking", EVENT, "received_at", "2026-02-29T00:00:00Z"),
    ("invoices", BILL, "currency", "XYZ"),
    ("invoices", BILL, "invoice_date", "01/02/2026"),
    ("invoices", BILL, "invoice_date", "2026-02-30"),
    ("invoices", BILL, "refund_claim", " "),
])
def test_field_errors(source, base, field, value):
    record = dict(base, **{field: value})
    result = validate(source, record)
    assert result.row is None and result.reason.startswith(field + ":")
    assert json.loads(result.raw_payload) == record


def test_missing_id_and_non_object():
    result = validate("tracking", dict(EVENT, event_id=" "))
    assert result.reason == "event_id: required" and result.record_id is None
    assert validate("tracking", None).reason == "record: expected an object"


def test_all_feeds_against_temporary_schema(tmp_path):
    path = tmp_path / "check.sqlite3"
    initialize(path)
    expected = {"orders": (181, 180, 179), "tracking": (713, 712, 711), "invoices": (187, 186, 186)}
    faults = {}
    with closing(sqlite3.connect(path)) as db:
        for source, results in inspect_feeds():
            valid = [r for r in results if r.row]
            distinct = {r.record_id: r.row for r in valid}
            assert (len(results), len(valid), len(distinct)) == expected[source]
            faults.update({r.record_id: r.reason for r in results if r.reason})
            table = "tracking_events" if source == "tracking" else source
            columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
            assert all(set(row) == set(columns) for row in distinct.values())
            params = ",".join(":" + col for col in columns)
            db.executemany(f"INSERT INTO {table} VALUES ({params})", distinct.values())
        assert db.execute("SELECT order_id FROM invoices WHERE invoice_id='I998'").fetchone() == ("O998",)
        assert db.execute("SELECT order_id FROM tracking_events WHERE event_id='E999-1'").fetchone() == ("O999",)
    assert faults == {"O010": "carrier: required",
                      "E007-X": "event_timestamp: unsupported timestamp 'bad-time'",
                      "I997": "invoiced_amount: invalid decimal amount 'unknown'"}
