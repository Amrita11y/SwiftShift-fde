"""On-time delivery by promised week, using the same SLA rule as reconciliation."""
from datetime import datetime, timedelta

import altair as alt

from src.generate_data import AS_OF
from src.reconciliation import SLA


def weekly_rates(report, cutoff=AS_OF):
    late = {f["order_id"] for f in report["findings"] if f["category"] == SLA}
    weeks = {}
    for order in report["eligible"]:
        due = datetime.fromisoformat(order["promised_at"])
        if due > cutoff:
            continue
        start = due.date() - timedelta(days=due.weekday())
        counts = weeks.setdefault(start, {"total": 0, "delayed": 0})
        counts["total"] += 1
        counts["delayed"] += int(order["order_id"] in late)
    return [
        dict(week=start.strftime("%d %b"), **counts,
             rate=1 - counts["delayed"] / counts["total"],
             delay_rate=counts["delayed"] / counts["total"])
        for start, counts in sorted(weeks.items())
    ]


def delivery_chart(rates):
    base = alt.Chart(alt.Data(values=rates)).encode(
        x=alt.X("week:O", sort=None, axis=alt.Axis(labelAngle=0, grid=False)),
        y=alt.Y("rate:Q", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(format=".0%", values=[0, .25, .5, .75, 1])),
        tooltip=[alt.Tooltip("week:O", title="Week starting"),
                 alt.Tooltip("rate:Q", title="On time", format=".2%"),
                 alt.Tooltip("delay_rate:Q", title="Delayed", format=".2%"),
                 alt.Tooltip("total:Q", title="Orders due"),
                 alt.Tooltip("delayed:Q", title="Late orders")],
    )
    area = base.mark_area(color=alt.Gradient(
        gradient="linear", x1=0, x2=0, y1=0, y2=1,
        stops=[alt.GradientStop(offset=0, color="#7662da"),
               alt.GradientStop(offset=1, color="#312f45")]))
    line = base.mark_line(color="#b6aaff", strokeWidth=2, point=True)
    return (area + line).properties(
        height=205, background="#29292c",
        # Streamlit adjusts padding.bottom when sizing the chart in the browser.
        padding={"top": 20, "right": 20, "bottom": 20, "left": 20},
        title=alt.Title("On-Time Delivery Performance", anchor="start", color="#fafafa",
                        fontSize=17, offset=20, subtitlePadding=7, subtitleColor="#c3c2ca",
                        subtitle="On-time share by promised week · Hover for delayed share"),
    ).configure_view(stroke=None).configure_axis(
        title=None, domain=False, ticks=False, labelColor="#c3c2ca", labelPadding=10,
        gridColor="#47464e", gridDash=[3, 4])
