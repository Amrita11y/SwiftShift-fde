import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

AS_OF = datetime(2026, 12, 1, tzinfo=UTC)
DATA = Path(__file__).resolve().parents[1] / "data"


def stamp(t):
    return t.isoformat().replace("+00:00", "Z")


def generate(folder=DATA, seed=42):
    rng = Random(seed)
    orders, events, bills = [], [], []
    for n in range(1, 101):
        order = f"O{n:03}"
        carrier = rng.choice(["PineParcel", "LakeFreight", "OakExpress"])
        start = AS_OF - timedelta(days=rng.randint(5, 30)) + timedelta(hours=8)
        rate = f"{rng.randint(10, 80)}.00"
        link = dict(order_id=order, shipment_id=f"S{n:03}", carrier=carrier)
        orders.append(dict(**link, customer_id=f"C{n%25:02}",
                           customer_tier="Enterprise" if n % 5 == 0 else "Standard",
                           order_date=stamp(start), promised_at=stamp(start + timedelta(days=3)),
                           order_value=f"{rng.randint(100, 900)}.00", contracted_rate=rate,
                           currency="USD", order_status="Delivered"))
        for step, (status, hours) in enumerate([
            ("PickedUp", 2), ("InTransit", 12), ("OutForDelivery", 40), ("Delivered", 45)
        ], 1):
            when = start + timedelta(hours=hours)
            events.append(dict(event_id=f"E{n:03}-{step}", order_id=order, carrier=carrier,
                               status=status, event_timestamp=stamp(when),
                               received_at=stamp(when + timedelta(minutes=2))))
        bills.append(dict(invoice_id=f"I{n:03}", **link, invoiced_amount=rate,
                          currency="USD", invoice_date=(start + timedelta(days=4)).date().isoformat(),
                          refund_claim="0.00"))

    # Controlled changes after the clean baseline. List indices are zero-based.
    events.append(events[0].copy())
    late_report = datetime.fromisoformat(events[6]["received_at"]) + timedelta(minutes=1)
    events[4]["received_at"] = stamp(late_report)
    orders.append(orders[8].copy())
    orders[9]["carrier"] = ""
    orders[20]["order_date"] = orders[20]["order_date"].replace("-", "/")
    # A late delivery and an unfinished journey, without reconciliation logic.
    events[86]["status"] = "Delayed"
    promised = datetime.fromisoformat(orders[21]["promised_at"])
    events[87].update(event_timestamp=stamp(promised + timedelta(hours=6)),
                      received_at=stamp(promised + timedelta(hours=6, minutes=2)))
    bills[21]["refund_claim"] = "15.00"
    orders[22]["order_status"] = "InTransit"
    del events[90:92]
    bills[2]["invoice_date"] = bills[2]["invoice_date"].replace("-", "/")
    bills[3]["invoiced_amount"] = "$" + bills[3]["invoiced_amount"]
    events.append(dict(events[16], event_id="E999-1", order_id="O999"))
    bills.append(dict(bills[5], invoice_id="I998", order_id="O998", shipment_id="S998"))
    events.append(dict(events[24], event_id="E007-X", event_timestamp="bad-time"))
    bills.append(dict(bills[7], invoice_id="I997", invoiced_amount="unknown"))
    for i in range(10, 20):
        bills.append(dict(bills[i], invoice_id=f"I{101+i-10}"))
    events.sort(key=lambda e: e["received_at"])

    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in [("orders.csv", orders), ("invoices.csv", bills)]:
        with (folder / name).open("w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (folder / "tracking.json").write_text(json.dumps(events, indent=2) + "\n",
                                          encoding="utf-8", newline="\n")


if __name__ == "__main__":
    generate()
