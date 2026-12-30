"""SwiftShip operations. All financial values come from the read-only report."""
import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path

import streamlit as st

from src.database import DATABASE
from src.delivery_chart import delivery_chart, palette, rolling_rates, shipment_chart, shipment_points
from src.diagnosis import plain_time, top_three
from src.email_generator import drafts
from src.ingestion import prepare
from src.reconciliation import BILL, load, summary, usd

st.set_page_config(page_title="SwiftShip | Operations", layout="wide")
ASSETS = Path(__file__).parent / "src"


def asset(name):
    return (ASSETS / name).read_text(encoding="utf-8-sig")


ledger = st.components.v2.component(
    "exception_ledger", html='<div class="ledger"><table aria-label="Shipment exceptions"></table></div>',
    css=asset("ledger.css"), js=asset("ledger.js"))
prepare(DATABASE)
report = load(DATABASE)
items = report["findings"]
metrics = summary(report)


def search_key(item):
    group = report["evidence"][item["order_id"]]
    tokens = [item["id"], item["order_id"], item["carrier"], item["reason"]]
    tokens.extend(e["event_id"] for e in group["events"])
    tokens.extend(b["invoice_id"] for b in group["invoices"])
    tokens.extend(b["shipment_id"] for b in group["invoices"])
    if group["order"]:
        tokens.append(group["order"]["shipment_id"])
    return " ".join(tokens).casefold()


def reset_filters():
    for key in ("carrier", "tier", "category"):
        st.session_state[key] = "All"
    st.session_state["search"] = ""


def evidence(oid, invoice_id=None, prefix="case"):
    group = report["evidence"][oid]
    invoices = sorted(group["invoices"], key=lambda b: b["invoice_id"] != invoice_id)
    order = group["order"]
    history = group["events"]
    latest = history[-1] if history else None
    highlights = [
        f'{usd(order["contracted_rate_usd_cents"])} contracted · Due {plain_time(order["promised_at"])}' if order else "",
        f'{latest["status"]} · {plain_time(latest["event_timestamp"])}' if latest else "",
        "  /  ".join(f'{b["invoice_id"]}  {usd(b["invoiced_amount_usd_cents"])}' for b in invoices),
    ]
    sources = [("ERP order", [group["order"]] if group["order"] else []),
               ("Tracking history", history), ("Invoices", invoices)]
    for index, (col, (label, records)) in enumerate(zip(st.columns(3), sources)):
        with col, st.container(border=True, gap="small", key=f"source_{prefix}_{index}"):
            st.markdown(f"**{label}** · {len(records)}")
            if not records:
                st.info("No matching record")
            else:
                st.html(f'<div class="highlight">{escape(highlights[index])}</div>')
            for row in records:
                if invoice_id and row.get("invoice_id") == invoice_id:
                    st.caption("◆ SELECTED INVOICE")
                with st.container(key="record_"+prefix+str(row.get("event_id") or row.get("invoice_id") or oid),
                                  gap=None):
                    for field, value in row.items():
                        if field == "raw_payload":
                            continue
                        if field.endswith("_usd_cents"):
                            field, value = field.removesuffix("_usd_cents"), usd(value)
                        st.caption(field.replace("_", " ").capitalize().replace(" id", " ID"))
                        st.text(str(value))
                with st.expander("Source fields"):
                    st.json(row["raw_payload"])


with st.sidebar:
    st.html('<div class="brand"><b>➤</b> SwiftShip</div><div class="label">OPERATIONS</div>')
    st.html('''<nav class="routes" aria-label="Operations">
        <a href="#overview" target="_self">Overview</a>
        <a href="#exceptions" target="_self">Exceptions</a>
        <a href="#evidence" target="_self">Source evidence</a>
        <a href="#diagnoses" target="_self">Diagnoses and drafts</a>
        <a href="#performance" target="_self">Delivery performance</a>
        <a href="#exposure" target="_self">Financial exposure</a>
        <a href="#quarantine" target="_self">Quarantine</a></nav>''')
    st.divider()
    dark = st.toggle("Dark mode", value=st.context.cookies.get("swiftship_theme") != "light", key="dark")
    st.caption("NOV 2026   /   USD   /   UTC")
    st.caption("Synthetic data · Read only")

colors = palette(dark)
tokens = ";".join(f"--ss-{k}:{v}" for k,v in colors.items())
st.html("<style>:root{" + tokens + "}" + asset("dashboard.css") + "</style>")
# Only the two predefined theme names can enter this script.
theme_name = "dark" if dark else "light"
st.html(f"""<script>document.cookie = 'swiftship_theme={theme_name}; Max-Age=31536000; Path=/; SameSite=Lax';</script>""",
        unsafe_allow_javascript=True)
with st.container(horizontal=True, vertical_alignment="center"):
    st.title("Operations overview", anchor="overview")
    st.caption("01 Dec 2026   /   00:00 UTC")
n = metrics["eligible"]
late = metrics["breaches"]
a, b, c, d = st.columns(4)
a.metric(r"Total \$ at risk", usd(metrics["total_cents"]), help="Estimated, recoverable and unverified USD exposure.")
b.metric("SLA breach rate", f"{late/n:.2%}" if n else "N/A",
         delta=f"{late} of {n} orders", delta_color="off", delta_arrow="off")
c.metric("Overcharges found", usd(metrics["by_type"].get(BILL, 0)),
         delta=f"{sum(i['category']==BILL for i in items)} bills", delta_color="off", delta_arrow="off")
d.metric("Quarantined records", metrics["quarantined"])
d.html('<a class="inspect" href="#quarantine" target="_self">Review records ↓</a>')

with st.container(key="explorer", border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Exception explorer", anchor="exceptions")
        st.button("Reset filters", on_click=reset_filters, icon=":material/restart_alt:")
    search, *filters = st.columns([1.3, 1, 1, 1.2])
    query = search.text_input("Search", placeholder="Order, shipment or invoice", key="search").strip().casefold()
    filtered = [i for i in items if not query or query in search_key(i)]
    for col, key, label in zip(filters, ("carrier", "tier", "category"),
                               ("Carrier", "Customer tier", "Exception type")):
        selected = col.selectbox(label, ["All"] + sorted({i[key] for i in items}), key=key)
        if selected != "All":
            filtered = [i for i in filtered if i[key] == selected]
    st.caption(f"{len(filtered)} of {len(items)} exceptions   /   {usd(sum(i['cents'] for i in filtered))} "
               "filtered exposure   ·   Select a row to inspect its sources. Overview totals stay global.")
    choices = {i["id"]: i for i in filtered}
    if choices:
        if st.session_state.get("case") not in choices:
            st.session_state.case = next(iter(choices))

        def pick():
            ref = st.session_state.ledger.picked
            if ref in choices:
                st.session_state.case = ref

        ledger(key="ledger", data=dict(rows=[dict(i, amount=usd(i["cents"])) for i in filtered],
               selected=st.session_state.case, colors=colors, dark=dark), on_picked_change=pick)
    else:
        st.info("No matching exceptions. Clear a filter to broaden the list.")

st.subheader("Source evidence", anchor="evidence")
if choices:
    def describe(key):
        i = choices[key]
        return f"{key}   ·   {i['order_id']}   ·   {i['category']}   ·   {usd(i['cents'])}"

    chosen = choices[st.selectbox("Selected exception", list(choices), key="case",
                                  format_func=describe, label_visibility="collapsed")]
    st.html(f'<div class="case"><b>{escape(chosen["reason"])}</b>'
            f'<span>{escape(chosen["exposure"])} · {escape(chosen["tier"])} · '
            f'{escape(chosen["carrier"])} · UTC</span></div>')
    evidence(chosen["order_id"], chosen["invoice_id"])
else:
    st.caption("No evidence selected")

st.subheader("Diagnoses and drafts", anchor="diagnoses")
st.caption("The three highest individual exposures. Filters do not change this section.")
cases = top_three(report)
if cases:
    for col, case in zip(st.columns(3), cases):
        with col, st.container(border=True):
            st.markdown(f"**{case['id']}**")
            st.html(f'<div class="amount"><span>{escape(case["exposure"])}</span><b>{escape(case["amount"])}</b></div>'
                    f'<p>{escape(case["diagnosis"])}</p><p><b>Next step</b> {escape(case["action"])}</p>')
else:
    st.info("No exceptions to diagnose.")
emails = drafts(report)
for tab, (name, label) in zip(st.tabs(["Carrier dispute", "Customer update"]),
                              [("carrier_dispute", "carrier dispute"), ("customer_update", "customer update")]):
    with tab:
        if emails[name]:
            ref, body = emails[name]
            st.caption(f"Based on {ref} · Draft for review. This app cannot send email.")
            st.code(body, language=None, wrap_lines=True)
            st.download_button(f"Download {label}", body, file_name=f"{name}.md",
                               mime="text/markdown", key=f"download_{name}")
        else:
            st.info(f"Not enough evidence for a {label} draft.")

with st.container(border=True):
    st.subheader("Delivery performance", anchor="performance")
    mode = st.segmented_control("Chart", ["Rolling 7 days", "Shipments", "Daily volume"],
                                required=True, default="Rolling 7 days", label_visibility="collapsed")
    rates = rolling_rates(report)
    if mode == "Rolling 7 days" and rates:
        st.caption("On-time share by promised date · Hover for rolling and daily counts")
        st.altair_chart(delivery_chart(rates, dark), theme=None, width="stretch")
    elif mode != "Rolling 7 days" and n:
        points = shipment_points(report)
        st.caption("All eligible orders by promised date, including future deadlines.")
        if mode == "Shipments":
            st.caption("Select one mark to inspect its order. Stalls take precedence over late delivery.")
            state = st.altair_chart(shipment_chart(points, dark), theme=None, width="stretch",
                                    key="dots", on_select="rerun")
            picked = state.selection.get("shipment", [])
            if picked and picked[0]["order"] in report["evidence"]:
                # A shipment can also be selected in the exception explorer.
                with st.container(key="plot_detail"):
                    evidence(picked[0]["order"], prefix="dot")
        else:
            st.altair_chart(shipment_chart(points, dark, bars=True), theme=None, width="stretch")
    else:
        st.caption("No delivery data for this period.")

st.subheader("Financial exposure", anchor="exposure")
fixes = [(f"{rank}. {title}", amount) for rank, (title, amount) in enumerate(metrics["fixes"], 1)]
for col, label, rows in zip(st.columns(3), ("Top 3 fixes", "Exposure by exception type", "Exposure by carrier"),
                            (fixes, metrics["by_type"].items(), metrics["by_carrier"].items())):
    with col, st.container(border=True):
        st.markdown(f"**{label}**")
        for title, amount in rows:
            st.html(f'<div class="amount"><span>{escape(title)}</span><b>{usd(amount)}</b></div>')
with st.expander("Calculation rules"):
    st.write("Demo rates per started late day: Enterprise USD 100, Standard USD 30. "
             "Cancelled orders are excluded from SLA. Above 2% tolerance, the full excess counts. "
             "Additional or cancelled charges count once. Unmatched invoices are unverified. "
             "Stalls add no separate penalty. Refund claims are evidence only.")

st.subheader("Quarantine", anchor="quarantine")
with closing(sqlite3.connect(DATABASE.resolve().as_uri()+"?mode=ro", uri=True)) as db:
    for source, ref, reason, raw, stamp, resolved in db.execute(
            """SELECT source,record_id,reason,raw_payload,quarantined_at,resolved_at
               FROM quarantine LEFT JOIN quarantine_resolutions USING(quarantine_id) ORDER BY quarantine_id"""):
        with st.expander(f"{source} · {ref or 'Missing ID'} · {'Resolved' if resolved else 'Open'}"):
            st.text(reason)
            st.caption(f"Quarantined {stamp}" + (f" · Corrected record loaded {resolved}" if resolved else ""))
            st.code(raw, language="json")
if not metrics["quarantined"]:
    st.caption("No open quarantined records.")
