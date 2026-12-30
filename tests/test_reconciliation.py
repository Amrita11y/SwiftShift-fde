import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest

from src.generate_data import AS_OF, stamp
from src.ingestion import ingest
from src.reconciliation import BILL, OTHER, SLA, STALL, load, reconcile, summary

ORDER = dict(order_id="A", shipment_id="S", customer_tier="Enterprise", carrier="X",
             order_status="InTransit", order_date=stamp(AS_OF-timedelta(days=10)),
             promised_at=stamp(AS_OF-timedelta(days=2)), contracted_rate_usd_cents=1000)


def event(minutes, status="InTransit"):
    return dict(order_id="A", carrier="X", event_id=str(minutes), status=status,
                event_timestamp=stamp(AS_OF-timedelta(minutes=minutes)), received_at=stamp(AS_OF))


def bill(amount, key="I"):
    return dict(invoice_id=key, order_id="A", shipment_id="S", carrier="X",
                invoiced_amount_usd_cents=amount, invoice_date="2026-11-29")


@pytest.mark.parametrize("minutes,late", [(2881, False), (2880, False), (2879, True)])
def test_deadline(minutes, late):
    r = reconcile([dict(ORDER, order_status="Delivered")], [event(minutes, "Delivered")], [])
    assert [x["cents"] for x in r["findings"]] == ([10000] if late else [])


@pytest.mark.parametrize("minutes,stalled", [(2879, False), (2880, False), (2881, True)])
def test_stall(minutes, stalled):
    history = [event(minutes), event(4000, "PickedUp")]
    r = reconcile([dict(ORDER, customer_tier="Standard")], history, [])
    assert r == reconcile(r["eligible"], reversed(history), [])
    assert any(x["category"] == STALL for x in r["findings"]) == stalled
    assert summary(r)["total_cents"] == 6000


@pytest.mark.parametrize("amount,excess", [(1000, 0), (1020, 0), (1021, 21)])
def test_rate(amount, excess):
    r = reconcile([ORDER], [], [bill(amount), bill(1200, "J")])
    assert summary(r)["by_type"][BILL] == excess + 1200


def test_cancel_conflict_and_orphan():
    bills = [bill(1200), bill(1200, "J")]
    r = reconcile([dict(ORDER, order_status="Cancelled")], [event(3600, "Delivered")], bills)
    assert summary(r)["by_type"] == {BILL: 2400, OTHER: 0}
    assert not r["eligible"]
    orphan = reconcile([], [event(3000)], bills)
    assert summary(orphan)["by_type"] == {OTHER: 2400}
    assert all(i["tier"] == "Unknown" for i in orphan["findings"])


def test_reversal_and_future_event():
    r = reconcile([ORDER], [event(4000, "Delivered"), event(3500), event(-5)], [])
    assert [x["id"] for x in r["findings"]] == ["STATE:A"]


def test_real_batch(tmp_path):
    path = tmp_path / "seed.db"
    ingest(path=path)
    r = load(path)
    assert r == load(path)
    s = summary(r)
    expected = {
        "SLA": "O022 O023 O035 O064 O080 O105 O149",
        "STALL": "O023 O080 O136",
        "RATE": "I031 I076 I151",
        "REPEAT": "I211 I212 I213 I214 I215",
        "CANCEL": "I091", "STATE": "O112",
        "UNKNOWN": "I010 I998", "TRACK": "O010 O999",
    }
    assert sorted(x["id"] for x in r["findings"]) == sorted(
        f"{kind}:{ref}" for kind, refs in expected.items() for ref in refs.split())
    assert (s["eligible"], s["breaches"], s["quarantined"]) == (178, 7, 3)
    assert {x["tier"] for x in r["findings"] if x["category"] == SLA} == {"Standard", "Enterprise"}
    assert all(x["cents"] == 0 for x in r["findings"] if x["category"] == STALL)
    assert len({x["carrier"] for x in r["findings"] if x["category"] == SLA}) == 3

    # Independent charge ledger. Aggregate scans before joining to orders.
    with closing(sqlite3.connect(path)) as db:
        ledger = db.execute("""
            WITH deliveries AS (
              SELECT order_id, min(event_timestamp) AS delivered
              FROM tracking_events WHERE status='Delivered' GROUP BY order_id
            ), late AS (
              SELECT o.*, CAST(strftime('%s', coalesce(delivered, ?)) AS INTEGER)
                     - CAST(strftime('%s', promised_at) AS INTEGER) AS seconds
              FROM orders o LEFT JOIN deliveries USING(order_id)
              WHERE order_status != 'Cancelled'
            ), bills AS (
              SELECT i.*, row_number() OVER (
                  PARTITION BY order_id, shipment_id ORDER BY invoice_date, invoice_id
              ) AS seq FROM invoices i WHERE invoiced_amount_usd_cents > 0
            )
            SELECT order_id, carrier, 'sla', ((seconds + 86399) / 86400) *
              CASE customer_tier WHEN 'Enterprise' THEN 10000 ELSE 3000 END
              FROM late WHERE seconds > 0
            UNION ALL
            SELECT invoice_id, i.carrier, CASE WHEN o.order_id IS NULL THEN 'unknown' ELSE 'bill' END,
              CASE WHEN o.order_id IS NULL OR seq > 1 OR order_status='Cancelled'
                   THEN invoiced_amount_usd_cents
                   WHEN invoiced_amount_usd_cents * 100 > contracted_rate_usd_cents * 102
                   THEN invoiced_amount_usd_cents - contracted_rate_usd_cents ELSE 0 END
            FROM bills i LEFT JOIN orders o USING(order_id, shipment_id)
        """, (stamp(AS_OF),)).fetchall()
    category = {"sla": SLA, "unknown": OTHER, "bill": BILL}
    actual = sorted((x["invoice_id"] or x["order_id"], x["carrier"], x["category"], x["cents"])
                    for x in r["findings"] if x["cents"])
    assert actual == sorted((ref, carrier, category[k], c) for ref, carrier, k, c in ledger if c)
    assert s["by_type"] == {BILL: 32300, OTHER: 4200, SLA: 48000, STALL: 0}
    assert s["by_carrier"] == {name: sum(c for _, carrier, _, c in ledger if carrier == name)
                               for name in ("PineParcel", "LakeFreight", "OakExpress")}
    assert sum(s["by_carrier"].values()) == s["total_cents"] == 84500
    assert [v for _, v in s["fixes"]] == [48000, 32300, 4200]
    assert [x["id"] for x in r["findings"][:3]] == ["SLA:O035", "SLA:O080", "SLA:O105"]


@pytest.mark.parametrize("seconds,amount", [(-1, 0), (0, 0), (1, 10000), (86400, 10000), (86401, 20000)])
@pytest.mark.parametrize("delivered", [True, False])
def test_deadline_seconds_and_day_rounding(seconds, amount, delivered):
    end = AS_OF - timedelta(hours=1) if delivered else AS_OF
    order = dict(ORDER, promised_at=stamp(end - timedelta(seconds=seconds)),
                 order_status="Delivered" if delivered else "InTransit")
    events = [event(60, "Delivered")] if delivered else []
    assert summary(reconcile([order], events, []))["total_cents"] == amount


@pytest.mark.parametrize("seconds,stalled", [(172799, False), (172800, False), (172801, True)])
def test_stall_by_actual_time(seconds, stalled):
    scan = dict(event(0), event_timestamp=stamp(AS_OF - timedelta(seconds=seconds)))
    assert any(x["category"] == STALL for x in reconcile([ORDER], [scan], [])["findings"]) == stalled


def test_ignore_reports_received_after_cutoff():
    future = dict(event(100, "Delivered"), received_at=stamp(AS_OF + timedelta(seconds=1)))
    result = reconcile([ORDER], [event(3000), future], [])
    assert {x["category"] for x in result["findings"]} == {SLA, STALL}


def test_one_charge_per_invoice_when_rules_overlap():
    for status, amount in [("Cancelled", 2600), ("InTransit", 1600)]:
        report = reconcile([dict(ORDER, order_status=status)], [], [bill(1200), bill(1400, "J")])
        charges = [x for x in report["findings"] if x["category"] == BILL]
        assert len({x["invoice_id"] for x in charges}) == len(charges) == 2
        assert sum(x["cents"] for x in charges) == amount
