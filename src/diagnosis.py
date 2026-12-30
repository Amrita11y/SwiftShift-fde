"""Part C uses only the ranked findings and evidence from a single Part B snapshot."""
from datetime import datetime

from src.generate_data import AS_OF, stamp
from src.reconciliation import BILL, SLA, STALL, usd


def plain_time(value):
    """Show a stored UTC timestamp in plain English without losing precision."""
    when = datetime.fromisoformat(value)
    return f"{when.day} {when:%b %Y, %H:%M}{when.strftime(':%S') if when.second else ''} UTC"


def ranked(report):
    return sorted(report["findings"], key=lambda item: (-item["cents"], item["id"]))


def linked(report, item):
    oid = item["order_id"]
    group = report["evidence"].get(oid)
    if not group:
        raise ValueError(f"No evidence for {oid}")
    order = group["order"]
    events, bills = group["events"], group["invoices"]
    if any(row["order_id"] != oid for row in [*events, *bills, *([order] if order else [])]):
        raise ValueError(f"Cross-order evidence for {oid}")
    ref = item["invoice_id"]
    if ref:
        bills = [b for b in bills if b["invoice_id"] == ref]
        if len(bills) != 1:
            raise ValueError(f"Missing or ambiguous invoice {ref} for {oid}")
    elif order:
        bills = [b for b in bills if b["shipment_id"] == order["shipment_id"]]
    return order, events, bills


def elapsed(start, end):
    seconds = int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return " ".join(f"{n} {unit}{'s' if n != 1 else ''}" for n, unit in
                    [(hours, "hour"), (minutes, "minute"), (seconds, "second")] if n) or "0 seconds"


def diagnose(report, item):
    order, events, bills = linked(report, item)
    oid = item["order_id"]
    latest = events[-1] if events else None
    delivery = next((e for e in events if e["status"] == "Delivered"), None)
    facts = [f"Order {oid} ({item['carrier']}, {item['tier']})."]
    if order:
        facts.append(f"Shipment {order['shipment_id']} was due by {plain_time(order['promised_at'])}.")
    else:
        facts.append("No matching ERP order. The deadline and contracted rate are unavailable.")
    if item["category"] == SLA and order:
        due = order["promised_at"]
        if delivery:
            when = delivery["event_timestamp"]
            facts.append(f"The delivery scan {delivery['event_id']} at {plain_time(when)} was {elapsed(due, when)} late.")
            delayed = next((e for e in events if e["status"] == "Delayed" and e["event_timestamp"] <= when), None)
            if delayed:
                facts.append(f"The carrier flagged a delay at {plain_time(delayed['event_timestamp'])} ({delayed['event_id']}).")
            action = f"Ask {item['carrier']} for the delay reason and verify the delivery time before assessing a penalty."
        else:
            facts.append(f"At {plain_time(stamp(AS_OF))}, the deadline had passed by {elapsed(due, stamp(AS_OF))} "
                         "with no delivery confirmation.")
            action = f"Ask {item['carrier']} for the current location and proof of delivery or a revised arrival estimate."
        facts.append("The tracking history does not establish the operational cause.")
    elif item["category"] == BILL:
        facts.append(item["reason"] + ".")
        action = "Check the invoice against the shipment agreement and request supporting documents or a correction."
    elif item["category"] == STALL:
        facts.append(item["reason"] + ".")
        action = "Request a fresh carrier scan and confirm the shipment location."
    else:
        facts.append(item["reason"] + ".")
        action = "Verify the order reference and status against the original source records."
    if not delivery or latest != delivery:
        if latest:
            when = latest["event_timestamp"]
            stalled = item["category"] != STALL and any(
                f["category"] == STALL and f["order_id"] == oid for f in report["findings"])
            facts.append(f"Last scan {latest['event_id']} was {latest['status']} at {plain_time(when)}, "
                         f"{elapsed(when, stamp(AS_OF))} before this report"
                         + (", so the shipment is also stalled (over 48 hours without a scan)." if stalled else "."))
        else:
            facts.append("No tracking scans are available.")
    if order:
        facts.append(f"Contracted rate {usd(order['contracted_rate_usd_cents'])}.")
    for bill in bills:
        facts.append(f"Invoice {bill['invoice_id']} dated {bill['invoice_date']} billed "
                     f"{usd(bill['invoiced_amount_usd_cents'])}.")
    if not bills:
        facts.append("No matching invoice is available.")
    if order and len(bills) == 1 and bills[0]["invoiced_amount_usd_cents"] == order["contracted_rate_usd_cents"]:
        facts.append("The billed amount matches the rate.")
    return dict(id=item["id"], amount=usd(item["cents"]), exposure=item["exposure"],
                diagnosis=" ".join(facts), action=action)


def top_three(report):
    return [diagnose(report, item) for item in ranked(report)[:3]]
