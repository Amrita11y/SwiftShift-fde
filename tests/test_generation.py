import csv
import json
from collections import Counter
from datetime import datetime
from decimal import Decimal

from src.generate_data import DATA, generate


def rows(name):
    with (DATA / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


orders = rows("orders.csv")
events = json.loads((DATA / "tracking.json").read_text())
bills = rows("invoices.csv")


def test_reproducible(tmp_path):
    generate(tmp_path)
    for name in ("orders.csv", "tracking.json", "invoices.csv"):
        assert (tmp_path / name).read_bytes() == (DATA / name).read_bytes()


def test_links_and_counts():
    lookup = {o["order_id"]: o for o in orders}
    assert len(lookup) == 180 and len(orders) == 181
    assert orders[8] == orders[-1]
    assert [o["order_id"] for o in orders if not o["carrier"]] == ["O010"]
    datetime.strptime(lookup["O021"]["order_date"], "%Y/%m/%dT%H:%M:%SZ")
    assert len(events) == 713
    assert len({b["invoice_id"] for b in bills}) == len(bills) == 187
    for feed, orphan in [(events, "O999"), (bills, "O998")]:
        assert [r["order_id"] for r in feed if r["order_id"] not in lookup] == [orphan]
        for r in feed:
            if r["order_id"] != orphan:
                o = lookup[r["order_id"]]
                assert r["carrier"] and (not o["carrier"] or r["carrier"] == o["carrier"])
                assert r.get("shipment_id", o["shipment_id"]) == o["shipment_id"]


def test_webhooks():
    counts = Counter(e["event_id"] for e in events)
    assert {k: v for k, v in counts.items() if v > 1} == {"E001-1": 2}
    a, b = [e for e in events if e["event_id"] == "E001-1"]
    assert a == b
    assert [e["event_id"] for e in events if e["order_id"] == "O002"] == [
        "E002-2", "E002-3", "E002-1", "E002-4"]
    assert events == sorted(events, key=lambda e: e["received_at"])
    invalid = []
    for e in events:
        try:
            datetime.fromisoformat(e["event_timestamp"])
        except ValueError:
            invalid.append(e["event_id"])
    assert invalid == ["E007-X"]


def test_billing():
    for i, (order, bill) in enumerate(zip(orders[:180], bills[:180], strict=True), 1):
        assert bill["order_id"] == order["order_id"]
        extra = {31: 5, 76: 12, 151: 8}.get(i, 0)
        expected = Decimal(order["contracted_rate"]) + extra
        assert bill["invoiced_amount"] == ("$" if i == 4 else "") + f"{expected:.2f}"
        datetime.strptime(bill["invoice_date"], "%Y/%m/%d" if i == 3 else "%Y-%m-%d")
    assert bills[181]["invoiced_amount"] == "unknown"
    for original, repeat in zip(bills[10:15], bills[182:], strict=True):
        assert repeat == dict(original, invoice_id=repeat["invoice_id"])


def test_clean_baseline_has_no_findings():
    from src.generate_data import baseline
    from src.reconciliation import reconcile
    from src.validation import validate

    master, journeys, invoices = baseline()
    def clean(name, feed):
        results = [validate(name, row) for row in feed]
        assert all(result.reason is None for result in results)
        return [result.row for result in results]
    r = reconcile(clean("orders", master.values()),
                  clean("tracking", [e for sequence in journeys.values() for e in sequence]),
                  clean("invoices", invoices.values()))
    assert len(r["eligible"]) == 180 and not r["findings"]


def test_seed_chronology_and_carrier_balance():
    from src.generate_data import AS_OF
    master = {o["order_id"]: o for o in orders}
    assert sorted(Counter(o["carrier"] for o in master.values() if o["carrier"]).values()) == [59, 60, 60]
    durations = set()
    for oid, order in master.items():
        start = datetime.fromisoformat(order["order_date"].replace("/", "-"))
        due = datetime.fromisoformat(order["promised_at"])
        assert (due-start).total_seconds() == 72*3600
        by_id = {e["event_id"]: e for e in events if e["order_id"] == oid and e["event_id"] != "E007-X"}
        last = start
        for _, e in sorted(by_id.items()):
            instant = datetime.fromisoformat(e["event_timestamp"])
            assert last < instant <= datetime.fromisoformat(e["received_at"]) <= AS_OF
            last = instant
            if e["status"] == "Delivered":
                durations.add(instant-start)
        expected = {"O091": 0, "O023": 2, "O080": 2, "O136": 2}
        assert len(by_id) == expected.get(oid, 4)
    assert len(durations) > 30
