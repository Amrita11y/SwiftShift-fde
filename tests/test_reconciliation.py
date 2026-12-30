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
    assert len({x["id"] for x in r["findings"]}) == len(r["findings"]) == 17
    assert (s["eligible"], s["breaches"], s["quarantined"]) == (99, 2, 3)
    with closing(sqlite3.connect(path)) as db:
        duplicate, = db.execute("SELECT sum(invoiced_amount_usd_cents) FROM invoices WHERE invoice_id BETWEEN 'I101' AND 'I110'").fetchone()
        unknown, = db.execute("SELECT sum(invoiced_amount_usd_cents) FROM invoices LEFT JOIN orders USING(order_id) WHERE orders.order_id IS NULL").fetchone()
    assert s["by_type"] == {BILL: duplicate, OTHER: unknown, SLA: 8*3000, STALL: 0}
    assert sum(s["by_carrier"].values()) == s["total_cents"] == 71100
    assert [v for _, v in s["fixes"]] == [39900, 24000, 7200]
    assert [x["id"] for x in r["findings"][:3]] == ["SLA:O023", "REPEAT:I109", "REPEAT:I110"]
