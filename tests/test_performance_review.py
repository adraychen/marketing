from datetime import date

from streamlit.testing.v1 import AppTest

from frontend import instagram_report, organic_dashboard
from frontend.performance import paid_rows, review, cohort, enrich
from frontend.meta_ads import platform_scope


def test_placement_and_missing_metrics():
    row = dict(ad_id="a", day="2026-01-01", campaign_id="c", publisher_platform="instagram",
               spend=10, impressions=200, clicks=6, inline_link_clicks=4, website_purchases=0,
               website_purchase_value=0, landing_page_views=3)
    data = dict(platform_coverage=True, platform_daily=[row, dict(row, publisher_platform="facebook", spend=100)],
                campaigns=[dict(id="c", objective="Sales", status="PAUSED")])
    item, = paid_rows(platform_scope(data, "instagram"), "ad", "CAD")
    assert item["ROAS"] == 0 and item["CPA"] is None
    assert item["Link CTR %"] == 2 and item["Visits / link clicks %"] == 75
    assert item["Spend"] == 10 and item["Objective"] == "Sales"
    data["platform_daily"].append(dict(row, day="2026-01-02", website_purchase_value=None))
    assert paid_rows(platform_scope(data, "instagram"), "ad", "CAD")[0]["ROAS"] is None


def test_reviews_separate_formats_and_age():
    from backend.organic_scope import POLICY_VERSION
    base = {"Reporting policy": POLICY_VERSION, "Content": "post", "Platform": "Instagram", "Content type": "Reel", "Performance scope": "Organic only",
            "Performance basis": "Lifetime Performance", "Publication date (UTC)": "2026-01-01",
            "Organic media views": 100, "Comments": 1}
    rows = [base, dict(base, Comments=0), dict(base, Comments=2), dict(base, Comments=None),
            {**base, "Content type": "photo"}, {**base, "Publication date (UTC)": "2026-01-08"}]
    ranked = review([enrich(r, date(2026, 1, 9)) for r in rows], "Comments per 1,000 views", cohort, "test")
    assert ranked[0]["Group median"] == 10
    assert sum(r["Group median"] is None for r in ranked) == 3
    assert ranked[-2]["Next test"] == "test"


def test_organic_instagram_split(monkeypatch):
    monkeypatch.setattr(organic_dashboard, "call", lambda *a, **k: {"items": [], "sources": []})
    def account(path, params, **kwargs):
        metadata = {"Graph API version": "v26.0", "Account": "@test", "Observed UTC": "2026-12-15T05:00:00Z",
                    "Start": params["start"], "End": params["end"], "Distribution breakdown": "media_product_type"}
        return [{**metadata, "API metric": "views", "Metric": "Views", "Paid": 192, "Value": 192, "Organic": None},
                {**metadata, "API metric": "total_interactions", "Metric": "Interactions", "Organic": 0}]
    monkeypatch.setattr(instagram_report, "call", account)
    app = AppTest.from_string("from frontend.organic_dashboard import show\nshow('/test')", default_timeout=20)
    app.session_state["organic-platform:/test"] = "Instagram"
    app.run()
    assert not app.exception
    assert all("192" not in str(frame.value) for frame in app.dataframe)
    assert any(m.label == "Organic account interactions" and m.value == "0" for m in app.metric)


def test_paid_and_content_render(monkeypatch):
    from frontend import meta_daily_charts
    monkeypatch.setattr(meta_daily_charts, "show_daily_charts", lambda *a: None)
    monkeypatch.setattr(organic_dashboard, "call", lambda *a, **k: dict(items=[], sources=[], page=[], availability=[]))
    app = AppTest.from_string("""
from datetime import date
from frontend.performance import social
from frontend import organic_dashboard
row = dict(ad_id='a', campaign_id='c', publisher_platform='instagram', day='2026-01-01', spend=4)
data = dict(platform_daily=[row], campaigns=[], platform_coverage=True)
social('/test','instagram',data,data,date(2026,1,1),date(2026,1,1),'CAD',['c'])
organic_dashboard.show('/test', analysis=True)
""", default_timeout=20).run()
    assert not app.exception
    assert app.dataframe[0].value["Spend"].iloc[0] == 4


def test_budget_screen():
    from frontend.marketing_overview import budget_check
    row = dict(Platform="Facebook Ads", Status="Imported", Spend=100)
    assert budget_check(row, 10, 300, 3, 10).startswith("Meets target")
    assert budget_check(row, 9, 300, 3, 10).startswith("Below sample")
    assert budget_check(dict(row, Status="Partial coverage"), 10, 300, 3, 10) == "Check coverage"
    assert budget_check(row, 10, None, 3, 10) == "Insufficient data"
    assert budget_check(dict(row, Platform="Google Ads"), 10, 300, 3, 10).startswith("Verify")


def test_failed_profile_does_not_confirm_zero(monkeypatch):
    def fail(*args, **kwargs):
        raise instagram_report.APIError("Instagram profile unavailable. Authentication failed")
    monkeypatch.setattr(instagram_report, "call", fail)
    monkeypatch.setattr(organic_dashboard, "call", lambda *a, **k: {
        "items": [], "sources": [{"source": "instagram", "status": "succeeded"}]})
    app = AppTest.from_string("from frontend.organic_dashboard import show\nshow('/test')", default_timeout=20)
    app.session_state["organic-platform:/test"] = "Instagram"
    app.run()
    assert not app.exception
    frame = app.dataframe[0].value
    assert frame["Data status"].iloc[0] == "Authentication failed"
    assert frame["Content published"].isna().all()
