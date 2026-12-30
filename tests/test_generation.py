import csv
import json
from collections import Counter
from datetime import datetime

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
    assert len(lookup) == 100 and len(orders) == 101
    assert orders[8] == orders[-1]
    assert [o["order_id"] for o in orders if not o["carrier"]] == ["O010"]
    datetime.strptime(lookup["O021"]["order_date"], "%Y/%m/%dT%H:%M:%SZ")
    assert len(events) == 401
    assert len({b["invoice_id"] for b in bills}) == len(bills) == 112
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
    for i, (order, bill) in enumerate(zip(orders[:100], bills[:100], strict=True), 1):
        assert bill["order_id"] == order["order_id"]
        assert bill["invoiced_amount"] == ("$" if i == 4 else "") + order["contracted_rate"]
        datetime.strptime(bill["invoice_date"], "%Y/%m/%d" if i == 3 else "%Y-%m-%d")
    assert bills[101]["invoiced_amount"] == "unknown"
    for original, repeat in zip(bills[10:20], bills[102:], strict=True):
        assert repeat == dict(original, invoice_id=repeat["invoice_id"])
