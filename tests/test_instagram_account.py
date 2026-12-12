from datetime import date
import httpx
import pytest
from streamlit.testing.v1 import AppTest
from backend.instagram_account import report
from frontend import instagram_report as ui, organic_dashboard

DAY = date(2026, 12, 10)


def test_account_without_media():
    def respond(req):
        if req.url.path.endswith("/123"):
            return httpx.Response(200, json={"username": "test", "followers_count": 11, "media_count": 0})
        params = req.url.params
        assert params["metric_type"] == "total_value"
        assert int(params["until"]) - int(params["since"]) == 86400
        key = params["metric"]
        if key == "website_clicks":
            return httpx.Response(400, json={"error": {"code": 100, "message": "invalid metric"}})
        return httpx.Response(200, json={"data": [{"name": key, "period": "day", "total_value": {"value": 0}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        rows = report(client, "", "123", "fake", "v27.0", DAY, DAY)
    values = {r["Metric"]: r["Value"] for r in rows}
    assert values["Followers"] == 11 and values["Published media"] == values["Views"] == 0
    assert values["Website clicks"] is None


def test_register():
    header = (",".join(ui.FIELDS) + "\n").encode()
    rows = ui.register(header + b"Watch,,,0,,,manual\nOther,2026-01-01,,,,,\n", DAY, DAY)
    assert len(rows) == 1 and rows[0]["Views"] == 0 and rows[0]["Reach"] is None
    with pytest.raises(ValueError):
        ui.register(header + b"Watch,,,192,,,\n", DAY, DAY)


def test_empty_catalog(monkeypatch):
    monkeypatch.setattr(organic_dashboard, "call", lambda *a, **k: {"items": [], "sources": []})
    monkeypatch.setattr(ui, "call", lambda *a, **k: [{"Metric": "Views", "Value": 0}])
    app = AppTest.from_string("from frontend.organic_dashboard import show\nshow('/orgs/test')", default_timeout=20)
    app.session_state["organic-platform:/orgs/test"] = "Instagram"
    app.run()
    assert not app.exception
    assert app.title[0].value == "Organic Marketing"
    assert not any("Account performance" in h.value for h in app.subheader)
    assert not any(m.label == "Views" for m in app.metric)
    assert not app.file_uploader
