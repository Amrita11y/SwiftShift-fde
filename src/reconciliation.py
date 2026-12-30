"""Read-only SwiftShip reconciliation. Every amount is integer USD cents."""
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta

from src.database import DATABASE, VERSION
from src.generate_data import AS_OF

SLA = "SLA breach"
BILL = "Billing overcharge"
STALL = "Stalled shipment"
OTHER = "Orphan or conflict"
ACTIVE = {"PickedUp", "InTransit", "Delayed", "OutForDelivery"}
DAILY = {"Enterprise": 10000, "Standard": 3000}
TOLERANCE_PERCENT = 2
ACTIONS = {SLA: "Prevent missed delivery deadlines", BILL: "Dispute excess carrier charges",
           OTHER: "Verify unmatched charges and records", STALL: "Trace inactive shipments"}
CLASSES = {SLA: "Estimated penalty", BILL: "Potential recovery",
           OTHER: "Unverified", STALL: "No incremental charge"}


def usd(cents):
    return f"${cents // 100:,}.{cents % 100:02}"


def load(path=DATABASE):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
            raise ValueError("Database needs an upgrade. Run python -m src.ingestion")
        def rows(table):
            return [dict(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY 1")]
        return reconcile(rows("orders"), rows("tracking_events"), rows("invoices"),
                         db.execute("""SELECT count(*) FROM quarantine WHERE quarantine_id NOT IN
                                       (SELECT quarantine_id FROM quarantine_resolutions)""").fetchone()[0])


def reconcile(orders, events, invoices, quarantined=0, cutoff=AS_OF):
    evidence = defaultdict(lambda: {"order": None, "events": [], "invoices": []})
    for order in orders:
        if datetime.fromisoformat(order["order_date"]) <= cutoff:
            evidence[order["order_id"]]["order"] = order
    for e in events:
        if max(datetime.fromisoformat(e[k]) for k in ("event_timestamp", "received_at")) <= cutoff:
            evidence[e["order_id"]]["events"].append(e)
    for b in invoices:
        if b["invoice_date"] <= cutoff.date().isoformat():
            evidence[b["order_id"]]["invoices"].append(b)

    findings, eligible = [], []
    for oid, group in sorted(evidence.items()):
        order = group["order"]
        history = group["events"]
        history.sort(key=lambda e: (e["event_timestamp"], e["event_id"]))
        bills = group["invoices"]
        bills.sort(key=lambda b: (b["invoice_date"], b["invoice_id"]))

        def add(category, code, reason, cents=0, source=None):
            ref = source["invoice_id"] if source else oid
            findings.append(dict(id=f"{code}:{ref}", order_id=oid, category=category,
                                 carrier=(source or order or history[-1])["carrier"],
                                 tier=order["customer_tier"] if order else "Unknown",
                                 reason=reason, cents=cents, exposure=CLASSES[category],
                                 invoice_id=source["invoice_id"] if source else None))

        if not order:
            if history:
                add(OTHER, "TRACK", "Tracking has no valid ERP order")
            for b in bills:
                add(OTHER, "UNKNOWN", "Invoice has no valid ERP order",
                    b["invoiced_amount_usd_cents"], b)
            continue

        cancelled = order["order_status"] == "Cancelled"
        latest = history[-1] if history else None
        delivery = next((e for e in history if e["status"] == "Delivered"), None)
        if cancelled and history:
            add(OTHER, "STATE", "Cancelled ERP order has carrier activity")
        elif delivery and latest["status"] != "Delivered":
            add(OTHER, "STATE", "Tracking reverted after delivery")
        elif latest and (order["order_status"] == "Delivered") != bool(delivery):
            add(OTHER, "STATE", "ERP and tracking disagree on delivery")

        if not cancelled:
            eligible.append(order)
            deadline = datetime.fromisoformat(order["promised_at"])
            end = datetime.fromisoformat(delivery["event_timestamp"]) if delivery else cutoff
            if end > deadline:
                full_days, remainder = divmod(end - deadline, timedelta(days=1))
                days = full_days + bool(remainder)
                label = "Delivered late" if delivery else "Overdue without delivery scan"
                add(SLA, "SLA", f"{label} · {days} started day(s)", days * DAILY[order["customer_tier"]])
            if latest and not delivery and latest["status"] in ACTIVE:
                if cutoff - datetime.fromisoformat(latest["event_timestamp"]) > timedelta(hours=48):
                    add(STALL, "STALL", "Over 48 hours without a scan · no extra penalty")

        billed = False
        rate = order["contracted_rate_usd_cents"]
        for b in bills:
            amount = b["invoiced_amount_usd_cents"]
            if b["shipment_id"] != order["shipment_id"]:
                add(OTHER, "SHIP", "Shipment ID disagrees with ERP", amount, b)
            elif cancelled and amount:
                add(BILL, "CANCEL", "Charge on cancelled shipment", amount, b)
            elif billed and amount:
                add(BILL, "REPEAT", "Additional invoice for shipment", amount, b)
            elif amount:
                billed = True
                if amount * 100 > rate * (100 + TOLERANCE_PERCENT):
                    add(BILL, "RATE", "Charge exceeds rate tolerance", amount - rate, b)

    findings.sort(key=lambda x: (-x["cents"], x["id"]))
    return dict(findings=findings, evidence=dict(evidence), eligible=eligible, quarantined=quarantined)


def totals(items, key):
    result = Counter()
    for item in items:
        result[item[key]] += item["cents"]
    return dict(sorted(result.items(), key=lambda pair: (-pair[1], pair[0])))


def summary(report):
    items = report["findings"]
    by_type = totals(items, "category")
    return dict(total_cents=sum(by_type.values()), by_type=by_type, by_carrier=totals(items, "carrier"),
                fixes=[(ACTIONS[k], v) for k, v in list(by_type.items())[:3]],
                eligible=len(report["eligible"]), breaches=sum(x["category"] == SLA for x in items),
                quarantined=report["quarantined"])


if __name__ == "__main__":
    report = load()
    print(json.dumps(summary(report), indent=2))
    for item in report["findings"][:3]:
        print(json.dumps(dict(item, evidence=report["evidence"][item["order_id"]])))
