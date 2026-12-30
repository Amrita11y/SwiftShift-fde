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
    assert [m.value for m in app.metric] == ["$711.00", "2.02%", "$399.00", "3"]
    assert len(app.selectbox[3].options) == 17
    app.selectbox[3].select("REPEAT:I109").run()
    assert not app.exception
    values = {x.value for x in app.text}
    assert {"O019", "E019-1", "E019-4", "I019", "I109"} <= values
    app.selectbox[1].select("Unknown").run()
    assert len(app.selectbox[3].options) == 4
    assert any(x.value == "No matching record" for x in app.info)
    app.selectbox[2].select("SLA breach").run()
    assert "No matching" in app.info[0].value
    app.selectbox[1].select("All").run()
    app.selectbox[0].select("OakExpress").run()
    assert not app.exception
    assert all("SLA:" in s for s in app.selectbox[3].options)
    assert app.metric[0].value == "$711.00"


def test_no_eligible_orders(tmp_path, monkeypatch):
    from src.database import initialize
    path = tmp_path / "empty.db"
    initialize(path)
    monkeypatch.setattr("src.database.DATABASE", path)
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    assert not app.exception
    assert app.metric[1].value == "N/A"
    assert "No matching" in app.info[0].value


def test_weekly_chart(tmp_path):
    from src.delivery_chart import delivery_chart, weekly_rates
    from src.reconciliation import load

    generate(tmp_path)
    path = tmp_path / "weekly.db"
    ingest(tmp_path, path)
    rates = weekly_rates(load(path))
    assert [(w["total"], w["delayed"]) for w in rates] == [(18, 0), (25, 1), (25, 0), (31, 1)]
    assert all(w["rate"] + w["delay_rate"] == 1 for w in rates)
    spec = delivery_chart(rates).to_dict()
    assert spec["layer"][0]["mark"]["type"] == "area"
    assert spec["padding"] == {"top": 20, "right": 20, "bottom": 20, "left": 20}
