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


def delivery_chart(rates):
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
    area = base.mark_area(color=alt.Gradient(
        gradient="linear", x1=0, x2=0, y1=0, y2=1,
        stops=[alt.GradientStop(offset=0, color="#7662da"),
               alt.GradientStop(offset=1, color="#312f45")]))
    line = base.mark_line(color="#b6aaff", strokeWidth=2, point=True)
    # Give each day a full-height hover target, even when its point is near 100%.
    hover = base.mark_rect(opacity=0.001).encode(y=alt.datum(0), y2=alt.datum(1))
    return (area + line + hover).properties(
        height=205, background="#29292c",
        # Streamlit adjusts padding.bottom when sizing the chart in the browser.
        padding={"top": 20, "right": 20, "bottom": 20, "left": 20},
        title=alt.Title("On-Time Delivery Performance", anchor="start", color="#fafafa",
                        fontSize=17, offset=20, subtitlePadding=7, subtitleColor="#c3c2ca",
                        subtitle="Rolling 7 days by promised date · Hover for counts"),
    ).configure_view(stroke=None).configure_axis(
        title=None, domain=False, ticks=False, labelColor="#c3c2ca", labelPadding=10,
        gridColor="#47464e", gridDash=[3, 4])
