import csv
import io
from datetime import date
from unittest.mock import MagicMock, patch

import httpx
import pytest

from backend import channel_data, content_jobs, content_repository, instagram_sync, main
from backend.channels import owned_tags
from backend.connectors import content, instagram
from frontend import organic_dashboard, views
from frontend.organic_conversions import outcomes
from frontend.organic_data import content_rows


START, END = date(2026, 12, 7), date(2026, 12, 13)
PARENT = "18023434724968984"
POST = "1448087135051498_122119793601534005"
LIFETIME = "Lifetime Performance"


def snapshot(day, **metrics):
    return {"observed_at": f"2026-12-{day}T20:00:00Z", "observed_day": f"2026-12-{day}",
            "api_version": "v26.0", "metrics": metrics}


def item(source, external_id):
    return {"id": "local", "title": "Watch", "source": source, "external_id": external_id,
            "published_at": "2026-12-13T15:00:24Z"}


@pytest.mark.parametrize("platform,identifier,kind,values", [
    ("Facebook", POST, "photo", {"post_media_view": 100, "post_media_view_organic": 65, "breakdown": "is_from_ads", "post_media_view_paid": 35, "post_total_media_view_unique": 3,
                                "post_clicks": 0, "reactions": 1, "availability": {"comments": "Permission unavailable"}}),
    ("Instagram", PARENT, "carousel", {"source": "Instagram Graph API", "views": 7, "reach": 3, "likes": 0, "saved": 0, "total_interactions": 0}),
])
def test_actual_organic_screen_and_download_use_one_latest_observation(monkeypatch, platform, identifier, kind, values):
    # The original bug lived in show(), after the otherwise-correct content adapter.
    ui = MagicMock()
    choices = {"Organic platform": platform, "Date range": "Custom",
               "Content publication": "Published during selected dates", "Content performance basis": LIFETIME,
               "Lifetime observation": "Latest available"}
    ui.radio.side_effect = lambda label, *a, **kw: choices[label]
    ui.date_input.return_value = START, END
    ui.columns.side_effect = lambda n: [MagicMock() for _ in range(n)]
    ui.selectbox.return_value = None
    ui.checkbox.return_value = False
    monkeypatch.setattr(organic_dashboard, "st", ui)
    monkeypatch.setattr(views, "st", ui)
    monkeypatch.setattr("frontend.instagram_report.account", lambda *a, **kw: {})
    earlier_values = ({"views": 72} if platform == "Instagram" else
                      {"post_media_view_organic": 72, "post_media_view_paid": 28})
    earlier = snapshot(13, **{**values, **earlier_values})
    latest = snapshot(14, **values)

    def api(path, params=None):
        if path.endswith("/content"):
            return {"items": [item(platform.lower(), identifier)], "sources": []}
        if path.endswith("/commerce"):
            return {"coverage": []}
        if path.endswith("facebook-analytics"):
            return {"page": [], "availability": []}
        if params["end"] < str(START):
            raise organic_dashboard.APIError("Comparison unavailable")
        return {"metadata": {"external_id": identifier, "content_type": kind},
                "snapshots": [earlier, earlier], "lifetime_snapshots": [earlier], "latest_lifetime": latest}

    monkeypatch.setattr(organic_dashboard, "call", api)
    organic_dashboard.show("/orgs/test")
    download = next(c.kwargs for c in ui.download_button.call_args_list if c.kwargs["file_name"].startswith("organic-content-"))
    frame = next(c.args[0] for c in ui.dataframe.call_args_list if "Platform ID" in c.args[0])
    exported = download["data"].decode("utf-8-sig")
    assert exported == frame.to_csv(index=False)
    row, = csv.DictReader(io.StringIO(exported))
    assert row["Performance basis"] == LIFETIME and row["Platform ID"] == identifier
    expected = "65" if platform == "Facebook" else "7"
    assert row["Organic media views"] == expected and row["Observed at (UTC)"] == latest["observed_at"]
    assert row["Website reporting period"] == "2026-12-07 to 2026-12-13"
    assert row["Export generated (UTC)"] and "decreased from 72" in row["Metric notes"]
    assert row["GA4 attribution"] == "Data not imported" and row["Shopify orders"] == ""
    if platform == "Facebook":
        assert row["Organic media views"] == "65"
        assert row["Organic reach"] == row["Comments"] == row["Link clicks"] == ""
        assert row["Unique media viewers"] == row["Post clicks"] == row["Likes / Reactions"] == ""
        assert "Permission unavailable" in row["Metric notes"] and row["Engagement rate"] == ""
    else:
        assert row["Organic media views"] == "7" and row["Organic reach"] == row["Saves"] == ""
        assert float(row["Engagement rate"]) == 0
    assert download["file_name"].endswith("-latest.csv")
    choices["Lifetime observation"] = "Through selected end date"
    ui.download_button.reset_mock()
    organic_dashboard.show("/orgs/test")
    download = next(c.kwargs for c in ui.download_button.call_args_list if c.kwargs["file_name"].startswith("organic-content-"))
    frame = [c.args[0] for c in ui.dataframe.call_args_list if "Platform ID" in c.args[0]][-1]
    assert download["data"].decode("utf-8-sig") == frame.to_csv(index=False)
    historical, = csv.DictReader(io.StringIO(download["data"].decode("utf-8-sig")))
    assert historical["Organic media views"] == "72" and historical["Newer observation (UTC)"] == latest["observed_at"]
    assert historical["Observation cutoff"] == "Through 2026-12-13"
    if platform == "Facebook":
        for obs in (earlier, latest):
            obs["metrics"].pop("post_media_view_organic")
            obs["metrics"].pop("post_media_view_paid")
        for cutoff in ("Through selected end date", "Latest available"):
            choices["Lifetime observation"] = cutoff
            ui.download_button.reset_mock()
            ui.dataframe.reset_mock()
            organic_dashboard.show("/orgs/test")
            download = next(c.kwargs for c in ui.download_button.call_args_list
                            if c.kwargs["file_name"].startswith("organic-content-"))
            frame = next(c.args[0] for c in ui.dataframe.call_args_list if "Platform ID" in c.args[0])
            csv_text = download["data"].decode("utf-8-sig")
            assert csv_text == frame.to_csv(index=False)
            missing, = csv.DictReader(io.StringIO(csv_text))
            assert missing["Organic media views"] == missing["Likes / Reactions"] == ""
            assert missing["Visibility definition"] == "Organic breakdown unavailable"
    choices["Content performance basis"] = "Selected Period Performance"
    ui.download_button.reset_mock()
    organic_dashboard.show("/orgs/test")
    download = next(c.kwargs for c in ui.download_button.call_args_list if c.kwargs["file_name"].startswith("organic-content-"))
    period, = csv.DictReader(io.StringIO(download["data"].decode("utf-8-sig")))
    assert period["Organic media views"] == period["Likes / Reactions"] == period["Organic media views"] == ""


def test_carousel_parent_and_separate_lifetime_metrics(monkeypatch):
    requested = []
    def reply(req):
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json={"data": [{"id": PARENT, "media_type": "CAROUSEL_ALBUM",
                "media_product_type": "FEED", "timestamp": "2026-12-13T15:00:24Z", "children": {"data": [{"id": "2"}]},
                "permalink": "https://www.instagram.com/p/Dg5JqCQBn6v/"}]})
        assert req.url.path == f"/v26.0/{PARENT}/insights"
        metric = req.url.params["metric"]
        requested.append(metric)
        assert dict(req.url.params) == {"period": "lifetime", "metric": metric}
        if metric == "views":
            return httpx.Response(200, json={"data": []})
        if metric == "likes":
            return httpx.Response(200, json={"data": [{"name": metric, "total_value": {"value": 0}}]})
        if metric == "reach":
            return httpx.Response(200, json={"data": [{"name": metric, "period": "day", "values": [{"value": 99}]}]})
        if metric == "comments":
            return httpx.Response(403, json={"error": {"code": 200, "message": "access_token=secret"}})
        return httpx.Response(200, json={"data": [{"name": metric, "period": "lifetime", "values": [{"value": 2}]}]})

    stored = []
    monkeypatch.setattr(instagram_sync, "database", MagicMock())
    monkeypatch.setattr(content_repository, "write_items", lambda *a: stored.extend(a[-1]))
    monkeypatch.setattr(content_repository, "read_items", lambda *a: [dict(stored[0], id="local")])
    monkeypatch.setattr(content_repository, "sync_status", MagicMock())
    save = MagicMock()
    monkeypatch.setattr(content_repository, "write_snapshot", save)
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert instagram_sync.sync(client, "org", "", "123", "secret", "v26.0")
    metrics = save.call_args.args[-1]
    assert requested == [*instagram.METRICS, "total_views","total_comments","total_likes","follows","profile_visits","reposts"]
    assert metrics["likes"] == 0 and metrics["shares"] == 2
    assert "views" not in metrics and "reach" not in metrics
    assert "Graph 200" in metrics["diagnostics"]["comments"] and "secret" not in str(metrics)
    row, = content_rows([item("instagram", PARENT)], {"local": {"latest_lifetime": snapshot(14, **metrics)}}, START, END, {}, latest=True)
    assert row["Likes / Reactions"] == 0 and row["Organic media views"] is None
    assert "may be delayed" in row["Metric notes"] and row["Engagement rate"] is None


@pytest.mark.parametrize("non_ad", [0, 2, None])
def test_facebook_breakdown_never_overwrites_total_or_infers_missing_bucket(non_ad):
    split_calls = []
    def reply(req):
        assert req.url.path.startswith(f"/v26.0/{POST}")
        metric = req.url.params.get("metric")
        if not metric:
            return httpx.Response(200, json={"reactions": {"summary": {"total_count": 1}}})
        assert req.url.params["period"] == "lifetime"
        if "breakdown" in req.url.params:
            split_calls.append(dict(req.url.params))
            rows = [{"dimension_values": ["true"], "value": 3}]
            if non_ad is not None:
                rows.append({"dimension_values": ["false"], "value": non_ad})
            entry = {"name": metric, "total_value": {"value": 5, "breakdowns": [
                {"dimension_keys": ["is_from_ads"], "results": rows}]}}
        elif metric == "post_media_view":
            entry = {"name": metric, "values": [{"value": 5}]}
        elif metric == "post_clicks":
            entry = {"name": "other", "values": [{"value": 9}]}
        else:
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [entry]})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = content.facebook_metrics(client, POST, "secret", "v26.0")
    assert split_calls == [{"metric": "post_media_view", "period": "lifetime", "breakdown": "is_from_ads"}]
    assert result["post_media_view"] == 5 and result.get("post_media_view_organic") == non_ad
    assert result["reactions"] == 1 and "post_clicks" not in result


def test_empty_breakdown_and_timeout_are_not_measurements():
    def reply(req):
        metric = req.url.params.get("metric")
        if metric == "post_clicks_by_type":
            return httpx.Response(200, json={"data": [{"name": metric, "values": [{"value": {}}]}]})
        raise httpx.ReadTimeout("secret", request=req)

    diagnostics, states = {}, {}
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = content.facebook_metrics(client, POST, "secret", "v26.0", availability=states, diagnostics=diagnostics)
    assert not result and states["post_clicks_by_type"] == "No data returned"
    assert "timed out" in diagnostics["post_media_view"] and "secret" not in str(diagnostics)


@pytest.mark.parametrize("second,exit_code", [
    ("unsplit", 0), ("verified-zero", 0), ("denied", 1), ("timeout", 1),
    ("rate-limit", 1), ("empty", 1), ("page-error", 1),
])
def test_worker_distinguishes_missing_facebook_segment_from_failed_requests(monkeypatch, second, exit_code):
    org = "00000000-0000-0000-0000-000000000001"
    monkeypatch.setattr(content_jobs, "MODE", "live")
    monkeypatch.setenv("CONTENT_ORGANIZATION_ID", org)
    monkeypatch.setenv("CONTENT_META_PAGE_ID", "42")
    monkeypatch.setenv("CONTENT_META_PAGE_ACCESS_TOKEN", "fixture-token")
    monkeypatch.setenv("CONTENT_META_API_VERSION", "v26.0")
    posts = [dict(id=k, external_id=k, data={}, url=None) for k in ("42_1", "42_2")]

    def reply(request):
        params = request.url.params
        case = second if "/42_2/" in request.url.path else "unsplit"
        if params.get("fields", "").startswith(("comments", "reactions")):
            return httpx.Response(400, json={"error": {"code": 10}})
        if params.get("metric") != "post_media_view" or case == "empty":
            return httpx.Response(200, json={"data": []})
        value = 100
        if "breakdown" in params:
            if case == "timeout":
                raise httpx.ReadTimeout("fixture-token", request=request)
            if case == "denied":
                return httpx.Response(403, json={"error": {"code": 200}})
            if case == "rate-limit":
                return httpx.Response(429, json={"error": {"code": 4}})
            if case == "verified-zero":
                value = {"false": 0, "true": 100}
        return httpx.Response(200, json={"data": [{"name": "post_media_view", "values": [{"value": value}]}]})

    db = MagicMock()
    db.return_value.__enter__.return_value.fetchone.return_value = {"acquired": True}
    client = httpx.Client(transport=httpx.MockTransport(reply))
    with patch.object(content_jobs.httpx, "Client", return_value=client), patch.object(content_jobs, "database", db), \
            patch.object(content_repository, "associate"), patch.object(content_jobs, "discovery", return_value=False), \
            patch.object(content_jobs, "organic_destinations", return_value=False), \
            patch.object(content_jobs, "page_insights", return_value=second == "page-error"), \
            patch.object(content_repository, "read_items", return_value=posts), \
            patch.object(content_repository, "write_snapshot") as write, patch.object(content_repository, "sync_status") as status:
        assert content_jobs.main([], platforms={"facebook"}) == exit_code
    assert status.call_args.args[1:3] == ("facebook_insights", "partial")
    note = status.call_args.args[-1]
    assert "Organic breakdown unavailable" in note and "fixture-token" not in note
    assert "optional fields" in note
    first = write.call_args_list[0].args[-1]
    assert first["post_media_view"] == 100 and "post_media_view_organic" not in first
    if second == "unsplit":
        assert "2 of 2" in note
    if second == "verified-zero":
        assert "1 of 2" in note and write.call_args.args[-1]["post_media_view_organic"] == 0
    if second == "denied":
        assert "Graph 200" in note
    if second == "empty":
        assert write.call_count == 1


def test_failed_facebook_refresh_retains_snapshot_and_redacts_provider_message():
    def denied(req):
        return httpx.Response(401, json={"error": {"code": 190, "message": "Bearer secret"}})
    post = {**item("facebook", POST), "data": {}, "url": None}
    with httpx.Client(transport=httpx.MockTransport(denied)) as client, patch.object(content_jobs, "database"), \
            patch.object(content_repository, "read_items", return_value=[post]), \
            patch.object(content_repository, "write_snapshot") as write, patch.object(content_repository, "sync_status") as status:
        assert content_jobs.post_insights(client, "org", "42", "secret", "v26.0")
    write.assert_not_called()
    assert "Graph 190" in str(status.call_args) and "secret" not in str(status.call_args)


def test_missing_total_keeps_independent_measurements_without_blending_observations():
    first = snapshot(12, post_media_view=18, reactions=4, shares=2)
    current = snapshot(13, reactions=0, comments=2, shares=0, post_media_view_organic=0, breakdown="is_from_ads",
                       availability={"post_media_view": "Unsupported metric"})
    data = {"local": {"lifetime_snapshots": [first, current, current]}}
    row, = content_rows([item("facebook", POST)], data, START, END, {})
    assert row["Organic media views"] == 0 and row["Engagement rate"] is None
    assert row["Total engagements"] is None and row["Organic media views"] == 0
    assert "Organic breakdown unavailable" in row["Metric notes"]
    data["local"]["latest_lifetime"] = snapshot(14, post_media_view=12, comments=1)
    row, = content_rows([item("facebook", POST)], data, START, END, {}, latest=True)
    assert row["Organic media views"] is None and row["Comments"] is None
    assert row["Total engagements"] is None and row["Shares"] is None


def test_unsupported_instagram_media_avoids_invalid_requests():
    client = MagicMock()
    result = instagram.insights(client, PARENT, "secret", "v26.0", "story")
    client.get.assert_not_called()
    assert set(result["availability"].values()) == {"Unsupported content type"}


def test_api_does_not_report_completion_for_skipped_sources(monkeypatch):
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setenv("CONTENT_ORGANIZATION_ID", "org")
    monkeypatch.setattr(content_repository, "database", MagicMock())
    def collect(*args, **kwargs):
        content_repository.sync_status("org", "facebook", "skipped", message="Missing Page access")
        return 0
    monkeypatch.setattr(content_jobs, "main", collect)
    result = main.sync_content_selected("org", "facebook", {"role": "admin"})
    assert result["status"] == "skipped" and "Missing Page access" in result["message"]


def test_disabled_order_import_is_recorded_without_extending_coverage(monkeypatch):
    monkeypatch.delenv("COMMERCE_SYNC_ENABLED", raising=False)
    with patch.object(content_repository, "database"), patch.object(content_jobs.commerce, "import_orders") as fetch:
        with content_repository.collect_sync_results() as records:
            content_jobs.commerce_sync(None, "org", "", "", "", "", 90)
    fetch.assert_not_called()
    assert records["shopify_orders"]["status"] == records["ga4_store"]["status"] == "skipped"
    assert "COMMERCE_SYNC_ENABLED" in records["shopify_orders"]["message"]


def test_coverage_and_attribution_independent_with_midnight_boundary():
    ga = dict(source="ga4_channels", start_day="2026-12-07", end_day="2026-12-12", complete=False,
              timezone="America/Toronto", account="1", collected_at="2026-12-13T20:00:00Z")
    data = {"coverage": [ga, dict(source="shopify_orders", complete=True)],
            "orders": [{"channel": "Direct / Unknown", "purchases": 1}]}
    result = outcomes(data, "Instagram", PARENT)
    assert result["GA4 attribution"] == "Outside import coverage" and result["Shopify attribution"] == "No matched tags"
    assert result["GA4 import coverage"].endswith("12-12") and result["Shopify orders"] is None
    ga.update(complete=True, end_day="2026-12-13")
    assert outcomes(data, "Instagram", PARENT)["GA4 attribution"] == "No matched tags"
    tags = {"sessionSource": "instagram", "sessionMedium": "organic_social", "sessionCampaignName": "okoo_organic",
            "sessionManualSource": "instagram", "sessionManualMedium": "organic_social",
            "sessionManualCampaignName": "okoo_organic", "sessionManualAdContent": "local"}
    row = dict(dimensions=tags, day=END, metrics={"sessions": 2, "ga4_purchases": 0})
    for published, matched in [("2026-12-13T05:00:01Z", None), ("2026-12-13T04:59:59Z", PARENT)]:
        registry = owned_tags([dict(item("instagram", PARENT), published_at=published)])
        entry, = channel_data.report_rows([row], registry, ga["timezone"])
        assert entry["content_id"] == matched
    data["channel_ga4"] = [dict(entry, property_id="1", timezone=ga["timezone"])]
    result = outcomes(data, "Instagram", PARENT)
    assert result["GA4 purchases"] == result["GA4 purchases / sessions %"] == 0 and result["Shopify orders"] is None
    ga["account"] = "other"
    assert outcomes(data, "Instagram", PARENT)["Tagged sessions"] is None
