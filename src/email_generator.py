"""Generate review-only communications. No network access or send action."""
import argparse
from pathlib import Path

from src.diagnosis import linked, plain_time, ranked, top_three
from src.generate_data import AS_OF, stamp
from src.reconciliation import BILL, SLA, load, usd

OUTPUTS = Path(__file__).resolve().parents[1] / "outputs"


def carrier_dispute(report):
    for item in ranked(report):
        if item["category"] != BILL or not item["invoice_id"] or item["cents"] <= 0:
            continue
        order, _, bills = linked(report, item)
        if not order:
            continue
        bill = bills[0]
        oid, sid = order["order_id"], order["shipment_id"]
        if sid != bill["shipment_id"] or bill["carrier"] != order["carrier"]:
            continue
        carrier, invoice = bill["carrier"], bill["invoice_id"]
        rate, amount = order["contracted_rate_usd_cents"], bill["invoiced_amount_usd_cents"]
        if item["id"].startswith("REPEAT:"):
            prior = next((b for b in report["evidence"][oid]["invoices"]
                          if b["shipment_id"] == sid and b["carrier"] == carrier
                          and b["invoiced_amount_usd_cents"] > 0
                          and (b["invoice_date"], b["invoice_id"]) < (bill["invoice_date"], invoice)), None)
            if not prior or amount != item["cents"]:
                continue
            detail = (f"Invoice {prior['invoice_id']} dated {prior['invoice_date']} already bills "
                      f"{usd(prior['invoiced_amount_usd_cents'])} for this shipment. "
                      f"Invoice {invoice} appears to repeat the charge.")
        elif item["id"].startswith("RATE:") and amount - rate == item["cents"]:
            detail = f"The invoice exceeds our agreed rate by {usd(amount - rate)}."
        elif item["id"].startswith("CANCEL:") and order["order_status"] == "Cancelled" and amount == item["cents"]:
            detail = "Our order record shows the shipment was cancelled."
        else:
            continue
        return item["id"], f"""Subject: Please review invoice {invoice} for shipment {sid} (order {oid})

Hello {carrier} Billing Team,

We are disputing {usd(item['cents'])} on invoice {invoice}, dated {bill['invoice_date']}, for order {oid} and shipment {sid}. The agreed rate is {usd(rate)} and the invoice lists {usd(amount)}.

{detail}

Please check the billing records and send a corrected invoice or credit note if the charge is in error. If it is valid, please share the supporting service record and authorization so we can reconcile the account.

Thank you,
SwiftShip Logistics
"""


def customer_update(report):
    for item in ranked(report):
        if item["category"] != SLA:
            continue
        order, events, _ = linked(report, item)
        if not order or not events or any(e["status"] == "Delivered" for e in events):
            continue
        latest = events[-1]
        if latest["status"] != "InTransit" or order["order_status"] != "InTransit":
            continue
        oid, sid = order["order_id"], order["shipment_id"]
        return item["id"], f"""Subject: Delivery update for order {oid} (shipment {sid})

Hello,

I'm sorry we can't confirm delivery of order {oid} by the promised time of {plain_time(order['promised_at'])}. The last update from {latest['carrier']} at {plain_time(latest['event_timestamp'])} showed shipment {sid} in transit. As of {plain_time(stamp(AS_OF))}, we have no delivery confirmation.

Our next step is to ask {latest['carrier']} to confirm the shipment's location and provide proof of delivery or a revised arrival estimate. We'll share the verified update with you as soon as we receive it.

Thank you for your patience,
SwiftShip Logistics
"""


def drafts(report):
    return {"carrier_dispute": carrier_dispute(report), "customer_update": customer_update(report)}


def documents(report):
    cases = top_three(report)
    emails = drafts(report)
    if len(cases) != 3 or not all(emails.values()):
        raise ValueError("Insufficient evidence for three diagnoses and both drafts")
    sections = [f"# Highest individual exposures at {plain_time(stamp(AS_OF))}"]
    for case in cases:
        sections.append(f"## {case['id']} · {case['exposure']} {case['amount']}\n\n"
                        f"{case['diagnosis']}\n\nNext step — {case['action']}")
    return {"diagnoses.md": "\n\n".join(sections) + "\n",
            **{name+".md": draft[1] for name, draft in emails.items()}}


def export(report, folder=OUTPUTS, check=False):
    files = documents(report)
    if not check:
        folder.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        path = folder / name
        if not check:
            path.write_text(body, encoding="utf-8", newline="\n")
        if not path.is_file() or path.read_text(encoding="utf-8") != body:
            raise ValueError(f"Missing or changed document: {path}")
    return list(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Compare saved files with a fresh database report")
    print("Verified", *export(load(), check=parser.parse_args().check))
