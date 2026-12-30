from streamlit.testing.v1 import AppTest

from src.generate_data import generate
from src.ingestion import ingest


def test_dashboard(tmp_path, monkeypatch):
    generate(tmp_path)
    path = tmp_path / "test.db"
    ingest(tmp_path, path)
    monkeypatch.setattr("src.database.DATABASE", path)
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    assert not app.exception
    assert [m.value for m in app.metric] == ["$845.00", "3.93%", "$323.00", "3"]
    assert len(app.selectbox[3].options) == 24
    app.selectbox[3].select("REPEAT:I213").run()
    assert not app.exception
    values = {x.value for x in app.text}
    assert {"O013", "E013-1", "E013-4", "I013", "I213"} <= values
    app.selectbox[1].select("Unknown").run()
    assert len(app.selectbox[3].options) == 4
    assert any(x.value == "No matching record" for x in app.info)
    app.selectbox[2].select("SLA breach").run()
    assert "No matching" in app.info[0].value
    app.selectbox[1].select("All").run()
    app.selectbox[0].select("OakExpress").run()
    assert not app.exception
    assert all("SLA:" in s for s in app.selectbox[3].options)
    assert app.metric[0].value == "$845.00"


def test_no_eligible_orders(tmp_path, monkeypatch):
    from src.database import initialize
    path = tmp_path / "empty.db"
    initialize(path)
    monkeypatch.setattr("src.database.DATABASE", path)
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    assert not app.exception
    assert app.metric[1].value == "N/A"
    assert "No matching" in app.info[0].value


def test_rolling_chart(tmp_path):
    from src.delivery_chart import delivery_chart, rolling_rates
    from src.reconciliation import load

    generate(tmp_path)
    path = tmp_path / "rolling.db"
    ingest(tmp_path, path)
    rates = rolling_rates(load(path))
    assert len(rates) == 24
    assert rates[0]["window"] == "01 Nov - 07 Nov"
    assert rates[-1]["window"] == "24 Nov - 30 Nov"
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(path)) as db:
        # Rebuild every point directly from promises and carrier scans.
        for day, point in enumerate(rates, start=7):
            date = f"2026-11-{day:02}"
            counts = db.execute("""
                WITH deliveries AS (
                  SELECT order_id, min(event_timestamp) AS delivered
                  FROM tracking_events WHERE status='Delivered' GROUP BY order_id
                ), due AS (
                  SELECT date(promised_at) AS day, delivered IS NULL OR delivered > promised_at AS late
                  FROM orders LEFT JOIN deliveries USING(order_id)
                  WHERE order_status != 'Cancelled' AND date(promised_at) BETWEEN date(:d, '-6 days') AND :d
                )
                SELECT count(*), sum(late), sum(day=:d), sum(late AND day=:d) FROM due
            """, {"d": date}).fetchone()
            assert counts == (point["total"], point["delayed"], point["daily_total"], point["daily_late"])
            assert point["rate"] == 1 - counts[1]/counts[0]
    assert all(w["rate"] + w["delay_rate"] == 1 for w in rates)
    spec = delivery_chart(rates).to_dict()
    assert spec["layer"][0]["mark"]["type"] == "area"
    assert spec["padding"] == {"top": 20, "right": 20, "bottom": 20, "left": 20}


def test_rolling_boundaries():
    from src.delivery_chart import rolling_rates
    from src.reconciliation import SLA
    due = ["2026-10-31T23:59:59Z", "2026-11-01T00:00:00Z",
           "2026-11-07T23:59:59Z", "2026-11-08T00:00:00Z",
           "2026-11-30T23:59:59Z", "2026-12-01T00:00:00Z"]
    r = {"eligible": [dict(order_id=str(n), promised_at=t) for n, t in enumerate(due)],
         "findings": [dict(order_id="1", category=SLA)]}
    points = rolling_rates(r)
    assert (points[0]["total"], points[0]["rate"], points[0]["daily_late"]) == (2, 0.5, 0)
    assert (points[1]["total"], points[1]["rate"]) == (2, 1)
    assert points[-1]["total"] == 1
    assert rolling_rates({"eligible": [], "findings": []}) == []


def test_search_theme_and_reset(tmp_path, monkeypatch):
    path = tmp_path / "lookup.db"
    ingest(path=path)
    monkeypatch.setattr("src.database.DATABASE", path)
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    app.text_input(key="search").set_value(" i013 ").run()
    assert app.selectbox(key="case").value == "REPEAT:I213"
    app.toggle(key="dark").set_value(False).run()
    assert app.selectbox(key="case").value == "REPEAT:I213"
    assert {"I013", "I213", "O013", "E013-4"} <= {t.value for t in app.text}
    app.text_input(key="search").set_value("missing-ref").run()
    assert len(app.selectbox) == 3
    assert not any(t.value == "I213" for t in app.text)
    app.button[0].click().run()
    assert len(app.selectbox(key="case").options) == 24
    assert not app.exception


def test_shipment_outcomes(tmp_path):
    from src.delivery_chart import shipment_chart, shipment_points
    from src.reconciliation import load
    path = tmp_path / "shipments.db"
    ingest(path=path)
    rows = shipment_points(load(path))
    assert len({r["order"] for r in rows}) == len(rows) == 178
    overdue = next(r for r in rows if r["order"] == "O023")
    assert overdue["status"] == "Stalled"
    assert "SLA breach" in overdue["flags"]
    from src.delivery_chart import palette
    for dark in (True, False):
        encoding = shipment_chart(rows, dark).to_dict()["encoding"]
        colors = dict(zip(encoding["color"]["scale"]["domain"], encoding["color"]["scale"]["range"]))
        assert colors == {"On time": palette(dark)["ink"], "Late": palette(dark)["accent"],
                          "Stalled": palette(dark)["accent"]}
        assert encoding["color"]["legend"] == encoding["shape"]["legend"]
        assert shipment_chart(rows, dark).to_dict()["params"][0]["name"] == "shipment"
        assert shipment_chart(rows, dark, bars=True).to_dict()["mark"]["type"] == "bar"


def test_overview_labels_ranking_and_breakdown(tmp_path, monkeypatch):
    path = tmp_path / "overview.db"
    ingest(path=path)
    monkeypatch.setattr("src.database.DATABASE", path)
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    assert not app.exception
    assert [m.label for m in app.metric] == [
        r"Total \$ at risk", "SLA breach rate", "Overcharges found", "Quarantined records"]
    assert [m.delta for m in app.metric][1:3] == ["7 of 178 orders", "9 bills"]
    page = " ".join(h.proto.body for h in app.get("html"))
    for title, amount in [("1. Prevent missed delivery deadlines", "$480.00"),
                          ("2. Dispute excess carrier charges", "$323.00"),
                          ("3. Verify unmatched charges and records", "$42.00"),
                          ("Billing overcharge", "$323.00"), ("Stalled shipment", "$0.00")]:
        assert f"<span>{title}</span><b>{amount}</b>" in page
    assert "Due 29 Nov 2026, 09:00 UTC" in page
    assert [e.label for e in app.expander if e.label.endswith("Open")] == [
        "orders · O010 · Open", "tracking · E007-X · Open", "invoices · I997 · Open"]
