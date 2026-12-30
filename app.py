"""Local Streamlit dashboard, backed by the normalized Part A database."""
import streamlit as st

from src.database import DATABASE
from src.delivery_chart import delivery_chart, rolling_rates
from src.ingestion import ingest
from src.reconciliation import BILL, load, summary, usd

st.set_page_config(page_title="SwiftShip | Operations", layout="wide")
if not DATABASE.exists():
    ingest(path=DATABASE)
report = load(DATABASE)
items = report["findings"]
metrics = summary(report)
st.caption("SWIFTSHIP   /   OPERATIONS                                     NOVEMBER 2026")
st.title("Shipment exceptions")
st.caption("As of 01 Dec 2026, 00:00 UTC  ·  All orders  ·  USD exposure, not realized losses")
n = metrics["eligible"]
late = metrics["breaches"]
a, b, c, d = st.columns(4)
a.metric("Total at risk", usd(metrics["total_cents"]))
b.metric(f"SLA breaches · {late} of {n}", f"{late/n:.2%}" if n else "N/A")
c.metric(f"Overcharges · {sum(i['category']==BILL for i in items)} bills",
         usd(metrics["by_type"].get(BILL, 0)))
d.metric("Quarantined records", metrics["quarantined"])

rates = rolling_rates(report)
if rates:
    st.altair_chart(delivery_chart(rates), theme=None, width="stretch")

left, right = st.columns(2)
left.subheader("Priority fixes")
for rank, (action, amount) in enumerate(metrics["fixes"], 1):
    left.text(f"{rank}. {action}   {usd(amount)}")
right.subheader("Exposure by carrier")
for carrier, amount in metrics["by_carrier"].items():
    right.text(f"{carrier}   {usd(amount)}")
with st.expander("Exposure by type and calculation rules"):
    for category, amount in metrics["by_type"].items():
        st.text(f"{category}   {usd(amount)}")
    st.write("Demo rates per started late day: Enterprise USD 100, Standard USD 30. "
             "Cancelled orders are excluded from SLA. Above 2% tolerance, the full excess counts. "
             "Additional or cancelled charges count once. Unmatched invoices are unverified. "
             "Stalls add no separate penalty. Refund claims are evidence only.")

st.divider()
st.subheader("Investigate records")
st.caption("Filters apply to the list and selected exposure below. The overview stays global.")
filtered = items
for col, key, label in zip(st.columns(3), ("carrier", "tier", "category"),
                           ("Carrier", "Customer tier", "Exception type")):
    selected = col.selectbox(label, ["All"] + sorted({i[key] for i in items}))
    if selected != "All":
        filtered = [i for i in filtered if i[key] == selected]
st.text(f"{len(filtered)} exceptions   /   {usd(sum(i['cents'] for i in filtered))} selected exposure")
if not filtered:
    st.info("No matching exceptions. Clear a filter to broaden the list.")
    st.stop()

choices = {i["id"]: i for i in filtered}
def describe(key):
    i = choices[key]
    return f"{key}   ·   {i['order_id']}   ·   {i['category']}   ·   {usd(i['cents'])}"

chosen = choices[st.selectbox("Select an exception · highest exposure first", list(choices),
                              format_func=describe)]
st.write(chosen["reason"])
st.caption(f"{chosen['exposure']}  ·  {chosen['tier']}  ·  {chosen['carrier']}")
group = report["evidence"][chosen["order_id"]]
for col, label, rows in zip(st.columns(3), ("ERP order", "Tracking history", "Invoices"),
                            ([group["order"]] if group["order"] else [], group["events"], group["invoices"])):
    with col:
        st.subheader(label)
        if not rows:
            st.info("No matching record")
        for row in rows:
            with st.container(border=True):
                if chosen["invoice_id"] and row.get("invoice_id") == chosen["invoice_id"]:
                    st.caption("SELECTED INVOICE")
                for field, value in row.items():
                    if field == "raw_payload":
                        continue
                    if field.endswith("_usd_cents"):
                        field, value = field.removesuffix("_usd_cents"), usd(value)
                    st.caption(field.replace("_", " ").capitalize())
                    st.text(str(value))
                with st.expander("Source fields"):
                    st.json(row["raw_payload"])
