"""Build clean linked records, then apply the documented November scenarios."""
import csv
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random

AS_OF = datetime(2026, 12, 1, tzinfo=UTC)
DATA = Path(__file__).resolve().parents[1] / "data"
CARRIERS = ("PineParcel", "LakeFreight", "OakExpress")


def stamp(t):
    return t.isoformat().replace("+00:00", "Z")


def baseline(seed=42):
    rng = Random(seed)
    # A balanced shuffle avoids assigning a worse delay probability to any carrier.
    carriers = list(CARRIERS) * 60
    rng.shuffle(carriers)
    orders, journeys, bills = {}, {}, {}
    for n, carrier in enumerate(carriers, 1):
        start = AS_OF - timedelta(days=rng.randint(5, 30)) + timedelta(hours=rng.randint(6, 15))
        rate = f"{rng.randint(10, 80)}.00"
        link = dict(order_id=f"O{n:03}", shipment_id=f"S{n:03}", carrier=carrier)
        orders[n] = dict(**link, customer_id=f"C{n%25:02}",
                         customer_tier="Enterprise" if n % 5 == 0 else "Standard",
                         order_date=stamp(start), promised_at=stamp(start + timedelta(hours=72)),
                         order_value=f"{rng.randint(100, 900)}.00", contracted_rate=rate,
                         currency="USD", order_status="Delivered")
        duration = rng.randint(28, 71)
        steps = [("PickedUp", rng.randint(1, 4)), ("InTransit", rng.randint(6, 16)),
                 ("OutForDelivery", duration - rng.randint(2, 7)), ("Delivered", duration)]
        journeys[n] = []
        for step, (status, hours) in enumerate(steps, 1):
            when = start + timedelta(hours=hours)
            journeys[n].append(dict(event_id=f"E{n:03}-{step}", order_id=link["order_id"],
                                    carrier=carrier, status=status, event_timestamp=stamp(when),
                                    received_at=stamp(when + timedelta(minutes=2))))
        bills[n] = dict(invoice_id=f"I{n:03}", **link, invoiced_amount=rate,
                        currency="USD", invoice_date=(start + timedelta(days=4)).date().isoformat(),
                        refund_claim="0.00")
    return orders, journeys, bills


def generate(folder=DATA, seed=42):
    orders, journeys, bills = baseline(seed)
    for n, hours in {22: 6, 35: 3, 64: 14, 105: 9, 149: 27}.items():
        promised = datetime.fromisoformat(orders[n]["promised_at"])
        journeys[n][2]["status"] = "Delayed"
        when = promised + timedelta(hours=hours)
        journeys[n][-1].update(event_timestamp=stamp(when), received_at=stamp(when + timedelta(minutes=2)))
        bills[n]["invoice_date"] = max(bills[n]["invoice_date"], when.date().isoformat())
    bills[22]["refund_claim"] = "15.00"

    # Three inactive journeys. The last is still inside its 72-hour promise.
    for n, age in {23: 118, 80: 85, 136: 64}.items():
        start = AS_OF - timedelta(hours=age)
        orders[n].update(order_status="InTransit", order_date=stamp(start),
                         promised_at=stamp(start + timedelta(hours=72)))
        bills[n]["invoice_date"] = (start + timedelta(days=1)).date().isoformat()
        journeys[n] = journeys[n][:2]
        for e, hours in zip(journeys[n], (2, 12), strict=True):
            when = start + timedelta(hours=hours)
            e.update(event_timestamp=stamp(when), received_at=stamp(when + timedelta(minutes=2)))

    orders[91]["order_status"] = "Cancelled"
    journeys[91] = []
    orders[112]["order_status"] = "InTransit"  # Carrier has proof of delivery.
    for n, excess in {31: 5, 76: 12, 151: 8}.items():
        bills[n]["invoiced_amount"] = f"{Decimal(orders[n]['contracted_rate']) + excess:.2f}"

    late_report = datetime.fromisoformat(journeys[2][2]["received_at"]) + timedelta(minutes=1)
    journeys[2][0]["received_at"] = stamp(late_report)
    orders[10]["carrier"] = ""
    orders[21]["order_date"] = orders[21]["order_date"].replace("-", "/")
    bills[3]["invoice_date"] = bills[3]["invoice_date"].replace("-", "/")
    bills[4]["invoiced_amount"] = "$" + bills[4]["invoiced_amount"]
    events = [e for journey in journeys.values() for e in journey]
    events.extend([journeys[1][0].copy(), dict(journeys[5][0], event_id="E999-1", order_id="O999"),
                   dict(journeys[7][0], event_id="E007-X", event_timestamp="bad-time")])
    events.sort(key=lambda e: e["received_at"])
    invoices = [*bills.values(), dict(bills[6], invoice_id="I998", order_id="O998", shipment_id="S998"),
                dict(bills[8], invoice_id="I997", invoiced_amount="unknown")]
    invoices.extend(dict(bills[n], invoice_id=f"I{200+n}") for n in range(11, 16))

    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in [("orders.csv", [*orders.values(), orders[9]]), ("invoices.csv", invoices)]:
        with (folder / name).open("w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (folder / "tracking.json").write_text(json.dumps(events, indent=2) + "\n",
                                          encoding="utf-8", newline="\n")


if __name__ == "__main__":
    generate()
