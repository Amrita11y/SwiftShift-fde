"""On-time delivery by rolling seven-day window, using the same SLA rule as reconciliation."""
from datetime import datetime, timedelta

import altair as alt

from src.generate_data import AS_OF
from src.reconciliation import SLA


def rolling_rates(report, cutoff=AS_OF):
    """One point per completed seven-day UTC window in the snapshot month."""
    end = cutoff.date() - timedelta(days=1)
    first = end.replace(day=1)
    late = {f["order_id"] for f in report["findings"] if f["category"] == SLA}
    due = [(datetime.fromisoformat(o["promised_at"]).date(), o["order_id"] in late)
           for o in report["eligible"]]
    points = []
    for offset in range(6, end.day):
        day = first + timedelta(days=offset)
        start = day - timedelta(days=6)
        window = [miss for d, miss in due if start <= d <= day]
        if not window:
            continue
        daily = [miss for d, miss in due if d == day]
        delay_rate = sum(window) / len(window)
        points.append(dict(day=day.strftime("%d %b"), window=f"{start:%d %b} - {day:%d %b}",
                           total=len(window), delayed=sum(window), rate=1 - delay_rate,
                           delay_rate=delay_rate, daily_total=len(daily), daily_late=sum(daily)))
    return points


def palette(dark):
    if dark:
        return dict(bg="#0e0d0c", panel="#171614", ink="#f6f3eb", muted="#bdb6aa",
                    edge="#36332e", soft="#211f1c", accent="#e1bd76")
    return dict(bg="#f2f1ed", panel="#fffefa", ink="#1c1b18", muted="#635e56",
                edge="#dbd8cf", soft="#f5f3ed", accent="#805914")


def styled(chart, colors):
    return chart.properties(
        height=210, background="transparent",
        padding={"top": 20, "right": 20, "bottom": 20, "left": 20},
    ).configure_view(stroke=None).configure_axis(
        title=None, domain=False, ticks=False, labelColor=colors["muted"], labelPadding=9,
        gridColor=colors["edge"], gridDash=[2, 4])


def delivery_chart(rates, dark=True):
    c = palette(dark)
    base = alt.Chart(alt.Data(values=rates)).encode(
        x=alt.X("day:O", sort=None, axis=alt.Axis(labelAngle=0, labelOverlap=True, grid=False)),
        y=alt.Y("rate:Q", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(format=".0%", values=[0, .25, .5, .75, 1])),
        tooltip=[alt.Tooltip("window:N", title="Promised dates"),
                 alt.Tooltip("rate:Q", title="On time", format=".2%"),
                 alt.Tooltip("delay_rate:Q", title="Delayed", format=".2%"),
                 alt.Tooltip("total:Q", title="Orders due"),
                 alt.Tooltip("delayed:Q", title="Late orders"),
                 alt.Tooltip("daily_total:Q", title="Due on final day"),
                 alt.Tooltip("daily_late:Q", title="Late on final day")],
    )
    area = base.mark_area(color=c["ink"], opacity=.09)
    line = base.mark_line(color=c["ink"], strokeWidth=2, point=alt.OverlayMarkDef(
        filled=True, color=c["accent"], size=28))
    hover = base.mark_rect(opacity=0.001).encode(y=alt.datum(0), y2=alt.datum(1))
    return styled(area + line + hover, c)


def shipment_points(report):
    """Each eligible shipment appears once. Stall takes visual priority over late."""
    from collections import defaultdict
    from src.reconciliation import STALL
    flags = defaultdict(set)
    for item in report["findings"]:
        flags[item["order_id"]].add(item["category"])
    rows = []
    for order in report["eligible"]:
        oid = order["order_id"]
        group = report["evidence"][oid]
        delivered = any(e["status"] == "Delivered" for e in group["events"])
        status = ("Stalled" if STALL in flags[oid] else "Late" if SLA in flags[oid]
                  else "On time" if delivered else "Pending")
        rows.append(dict(order=oid, shipment=order["shipment_id"], carrier=order["carrier"],
                         due=order["promised_at"][:10], status=status,
                         flags=", ".join(sorted(flags[oid])) or "None"))
    counts = defaultdict(int)
    for row in sorted(rows, key=lambda r: (r["due"], r["status"] != "On time", r["order"])):
        counts[row["due"]] += 1
        row["level"] = counts[row["due"]]
    return rows


def shipment_chart(rows, dark, bars=False):
    c = palette(dark)
    statuses = [s for s in ("On time", "Late", "Stalled", "Pending") if any(r["status"] == s for r in rows)]
    base = alt.Chart(alt.Data(values=rows)).encode(
        x=alt.X("due:T", timeUnit="utcyearmonthdate", axis=alt.Axis(
            format="%d %b", labelAngle=0, labelOverlap=True, grid=False, tickCount=6)))
    if bars:
        return styled(base.mark_bar(color=c["ink"], cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
            y=alt.Y("count():Q", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("due:T", timeUnit="utcyearmonthdate", title="Promised date"),
                     alt.Tooltip("count():Q", title="Orders due")]), c)
    pick = alt.selection_point(name="shipment", fields=["order"], toggle=False)
    scale = alt.Scale(domain=statuses, range=[{"On time":"circle","Late":"diamond",
                      "Stalled":"triangle-up","Pending":"square"}[s] for s in statuses])
    colors = alt.Scale(domain=statuses, range=[c["ink"] if s == "On time" else c["accent"] for s in statuses])
    # Sharing one legend makes its colours and shapes match the points.
    legend = alt.Legend(title=None, orient="bottom", labelColor=c["ink"], columns=2)
    return styled(base.mark_point(filled=True, size=64).encode(
        y=alt.Y("level:Q", axis=alt.Axis(tickMinStep=1)),
        shape=alt.Shape("status:N", scale=scale, legend=legend),
        color=alt.Color("status:N", scale=colors, legend=legend),
        opacity=alt.condition(pick, alt.value(1), alt.value(.35)),
        tooltip=[alt.Tooltip(k+":N", title=k.capitalize()) for k in
                 ("order", "shipment", "carrier", "due", "status", "flags")],
    ).add_params(pick), c)
