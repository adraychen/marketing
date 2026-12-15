import csv
import io
import json
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from frontend import organic_dashboard as ui
from frontend.organic_data import comparable, content_rows, engagement_rate, metrics, published, scoped_items, series, total
from frontend.views import table

START, END = date(2026, 11, 10), date(2026, 11, 11)
BLOG = {"id": "article", "source": "shopify", "title": "Older article", "published_at": "2026-10-01T00:00:00Z",
        "url": "https://example.org/article", "campaigns": []}
POST = {**BLOG, "id": "post", "source": "facebook", "title": "Post"}


def row(report="gsc_page", day="2026-11-10", **values):
    return {"report": report, "day": day, "source_account": "property", "currency": None,
            "timezone": "America/Toronto", "segment": "", "metrics": values}


def test_activity_dates_include_old_content_and_publication_count_is_separate():
    data = {"article": {"daily": [row(impressions=10, clicks=0)]}}
    result = content_rows([BLOG], data, START, END, {})[0]
    assert result["Organic impressions"] == 10
    assert result["Link clicks"] == 0
    assert result["Organic reach"] is None
    assert published([BLOG], [], "Shopify Blog", START, END) == 0
    assert published([], [], "Instagram", START, END) is None


def test_lifetime_and_destination_context_are_not_post_period_activity():
    data = {"post": {"snapshots": [{"observed_at": "2026-11-10T00:00:00Z", "api_version": "v26.0", "metrics": {"post_media_view": 900, "reactions": 100}}],
                     "daily": [row("ga4_traffic", sessions=70, ecommercePurchases=9)]}}
    result = content_rows([POST], data, START, END, {}, "Selected Period Performance")[0]
    assert all(result[k] is None for k in ("Organic media views", "Total engagements", "Website sessions", "Conversions"))


def test_lifetime_default_as_of_values_and_csv_match_without_zero_filling():
    photo = {**POST, "id": "photo"}
    reel = {**POST, "url": "https://www.facebook.com/reel/2250357188868032/"}
    def snapshot(day, **values):
        return {"observed_at": day + "T20:00:00Z", "observed_day": day, "api_version": "v26.0", "metrics": values}
    data = {
        "photo": {"lifetime_snapshots": [snapshot("2026-11-01", post_media_view=100, post_media_view_organic=41, breakdown="is_from_ads",
                    post_total_media_view_unique=13, reactions=2, post_clicks_by_type={"photo view": 1})]},
        "post": {"lifetime_snapshots": [snapshot("2026-11-10", post_media_view=9, post_media_view_organic=0, breakdown="is_from_ads", reactions=1,
                    fb_reels_total_plays=91, post_video_view_time=342804, post_video_avg_time_watched=5041,
                    post_clicks_by_type={"link clicks": 0}), snapshot("2026-11-12", post_media_view_organic=999)]}}
    rows = content_rows([photo, reel], data, START, END, {})
    assert rows[0]["Organic media views"] == 41  # Before start but valid as of end.
    assert rows[0]["Link clicks"] is None  # Photo views are not link clicks.
    assert rows[1]["Organic media views"] == 0  # No future observation or zero replacement.
    assert rows[1]["Reel plays"] is None
    assert rows[1]["Reel watch time (seconds)"] is None
    assert rows[1]["Reel average watch time (seconds)"] is None
    assert rows[1]["Link clicks"] is None
    assert rows[1]["Total engagements"] is None
    with patch("frontend.views.st") as mocked:
        table(rows, "lifetime.csv")
    frame = mocked.dataframe.call_args.args[0]
    exported = mocked.download_button.call_args.kwargs["data"].decode("utf-8-sig")
    assert exported == frame.to_csv(index=False)
    csv_rows = list(csv.DictReader(io.StringIO(exported)))
    assert csv_rows[1]["Comments"] == csv_rows[1]["Total engagements"] == ""
    assert float(csv_rows[1]["Organic media views"]) == 0
    period = content_rows([photo, reel], data, START, END, {}, "Selected Period Performance")
    assert all(r["Organic media views"] is None for r in period)
    assert all(r["Visibility definition"] == "Period data unavailable; lifetime data available" for r in period)


def test_paid_and_all_source_sessions_do_not_enter_organic_sessions():
    rows = []
    for channel, scope, value in (("Organic Search", "landing_sessions", 4),
                                  ("Paid Social", "landing_sessions", 800),
                                  ("Organic Search", "article_views", 900)):
        entry = row("ga4_traffic", sessions=value, engagedSessions=2)
        entry["segment"] = json.dumps({"sessionDefaultChannelGroup": channel, "traffic_scope": scope})
        rows.append(entry)
    rows.append(row("ga4_landing", sessions=1000, ecommercePurchases=5))
    values = metrics([BLOG], {"article": {"daily": rows}})
    assert total(values["Organic article landing sessions"], START, END) == 4
    assert not any("all traffic" in label for label in values)
    assert engagement_rate(values, START, END) == .5


def test_multiple_properties_and_missing_fields_do_not_create_totals():
    first = row(impressions=3)
    assert series([first, {**first, "source_account": "other"}], "gsc_page", "impressions") == {}
    assert series([first], "gsc_page", "clicks") == {"2026-11-10": None}
    assert total({}, START, END) is None


def test_legacy_landing_rows_without_session_provenance_stay_excluded():
    tagged = {**row("tagged", sessions=2, ecommercePurchases=0), "item_id": "article"}
    values = metrics([POST, {**POST, "id": "other"}], {
        "post": {"tagged_landing": [tagged]}, "other": {"tagged_landing": [tagged]}})
    assert not values


def test_comparison_requires_full_dates_and_nonzero_baseline():
    values = {"2026-11-08": 2, "2026-11-09": 2, "2026-11-10": 4, "2026-11-11": 4}
    assert comparable(values, values, START, END, date(2026, 11, 8), date(2026, 11, 9)) == "+100.0%"
    del values["2026-11-09"]
    assert comparable(values, values, START, END, date(2026, 11, 8), date(2026, 11, 9)) is None


def test_chart_alignment_preserves_original_dates_and_gaps():
    fig = ui.figure({"2026-11-08": 0, "2026-11-10": 3}, "Views", START, END)
    assert list(fig.data[0].y) == [3, None]
    assert list(fig.data[1].y) == [0, None]
    assert list(fig.data[1].x) == ["2026-11-10", "2026-11-11"]
    assert list(fig.data[1].customdata) == ["2026-11-08", "2026-11-09"]
    assert fig.data[0].connectgaps is False


def test_page_organic_views_exclude_paid_totals_and_unpartitioned_net_follows():
    def page_row(metric, value):
        return {"page_id": "page", "metric": metric, "day": "2026-11-10", "basis": "day", "value": value,
                "api_version": "v26.0", "reporting_offset": "-08:00", "collected_at": "2026-11-11T00:00:00Z"}
    page = {"page": [page_row("page_video_views_organic", 7), page_row("page_video_views_paid", 500),
                     page_row("page_media_view", 800), page_row("page_daily_follows_unique", 2),
                     page_row("page_daily_unfollows_unique", 3)]}
    result = metrics([POST], {}, page)
    assert total(result["Organic 3-second video views"], START, END) == 7
    assert "Facebook net follows · Page-wide" not in result
    assert not any("paid" in k or "media" in k for k in result)


def test_content_request_error_is_distinct_from_unavailable():
    result = content_rows([BLOG], {}, START, END, {"article": "Could not load"})[0]
    assert result["Data status"] == "Error"
    assert result["Organic media views"] is None


def test_csv_contains_only_selected_content_and_current_activity():
    data = {"article": {"daily": [row(day="2026-11-08", impressions=900), row(impressions=0)]}}
    selected = scoped_items([BLOG, POST], "Shopify Blog", "article")
    with patch("frontend.views.st") as mocked:
        table(content_rows(selected, data, START, END, {}), "organic.csv")
    rows = list(csv.DictReader(io.StringIO(mocked.download_button.call_args.kwargs["data"].decode("utf-8-sig"))))
    assert len(rows) == 1 and rows[0]["Content ID"] == "article"
    assert rows[0]["Organic impressions"] == "0"
    assert rows[0]["Organic reach"] == ""


@pytest.mark.parametrize("platform,selected,expected", [
    ("All Organic", None, {"article", "post"}), ("Facebook", "post", {"post"}),
    ("Shopify Blog", "article", {"article"}), ("Instagram", None, set()), ("Reddit", None, set())])
def test_page_filters_requests_tables_and_exports(monkeypatch, platform, selected, expected):
    mocked = MagicMock()
    mocked.radio.side_effect = lambda label, *a, **kw: platform if label == "Organic platform" else "Custom"
    mocked.date_input.return_value = (START, END)
    mocked.selectbox.return_value = selected
    mocked.checkbox.return_value = False
    mocked.button.return_value = False
    mocked.columns.side_effect = lambda n: [MagicMock() for _ in range(n)]
    monkeypatch.setattr(ui, "st", mocked)
    # Details have their own established rendering; this test checks the main reporting path.
    monkeypatch.setattr("frontend.content_marketing.show_article", MagicMock())
    monkeypatch.setattr("frontend.content_marketing.show_facebook", MagicMock())
    monkeypatch.setattr("frontend.content_marketing.external_link", MagicMock())
    tables, requests = [], []
    monkeypatch.setattr(ui, "table", lambda rows, **kw: tables.append((rows, kw)))

    def api(path, params=None):
        requests.append((path, params))
        if path.endswith("/content"):
            return {"items": [BLOG, POST], "sources": [], "campaigns": []}
        if path.endswith("facebook-analytics"):
            return {"page": [], "availability": []}
        return {"daily": [row(day=params["start"], impressions=7, clicks=0)], "metadata": {}, "snapshots": []}

    monkeypatch.setattr(ui, "call", api)
    ui.show("/orgs/test")
    content = next(rows for rows, kw in tables if kw.get("download_name", "").startswith("organic-content-"))
    assert {r["Content ID"] for r in content} == expected
    requested_ids = {path.rsplit("/", 1)[-1] for path, _ in requests if "/items/" in path}
    assert requested_ids == ({"article", "post"} if platform == "All Organic" else expected)
    for path, params in requests:
        if params:
            assert (params["start"], params["end"]) in {("2026-11-08", "2026-11-09"), ("2026-11-10", "2026-11-11")}
    assert all("ads" not in path for path, _ in requests)


def test_streamlit_dashboard_widgets_and_shared_tool_dates(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from frontend import content_marketing, facebook_analytics, organic_summary

    def api(path, params=None):
        if path.endswith("/content"):
            return {"items": [{**BLOG, "active": True}, {**POST, "active": True}], "sources": [], "campaigns": []}
        if path.endswith("facebook-analytics"):
            return {"page": [], "availability": [], "pages": [], "manual": [], "can_edit": False}
        return {"daily": [row(day=params["start"], impressions=7, clicks=0, position=1)],
                "metadata": {}, "snapshots": [], "links": []}

    for module in (ui, content_marketing, organic_summary, facebook_analytics):
        monkeypatch.setattr(module, "call", api)
    app = AppTest.from_string("from frontend.organic_dashboard import show\nshow('/orgs/test')", default_timeout=30).run()
    assert not app.exception
    assert next(r for r in app.radio if r.label == "Organic platform").options == ["All Organic", "Facebook", "Instagram", "Reddit", "Shopify Blog"]
    assert next(r for r in app.radio if r.label == "Content performance basis").value == "Lifetime Performance"
    next(r for r in app.radio if r.label == "Content performance basis").set_value("Selected Period Performance").run()
    assert not app.exception
    next(r for r in app.radio if r.label == "Content performance basis").set_value("Lifetime Performance").run()
    next(r for r in app.radio if r.label == "Content publication").set_value("All publication dates").run()
    app.radio[0].set_value("Shopify Blog").run()
    next(s for s in app.selectbox if s.label == "Organic content").set_value("article").run()
    assert not app.exception
    next(c for c in app.checkbox if c.label == "Open existing content tools").check().run()
    assert not app.exception
    assert len(app.date_input) == 0  # All content tools inherit the selected preset dates.
    app.radio[0].set_value("Facebook").run()
    next(s for s in app.selectbox if s.label == "Organic content").set_value("post").run()
    assert not app.exception
    next(c for c in app.checkbox if c.label == "Open existing content tools").check().run()
    assert not app.exception  # Lifetime tables must not duplicate download widget keys.
    assert len(app.date_input) == 0
