"""Cross-surface checks for mixed totals, verified zeros and attribution conflicts."""
from copy import deepcopy
from datetime import date
import json

import pytest

from backend.channel_data import report_rows
from backend.channels import classify, owned_tags
from backend.organic_links import tracked_url
from backend.organic_scope import FB_VIEW, NO_SPLIT, article_activity, metric_scope, social_metrics
from frontend import reports
from frontend.meta_ads import platform_scope
from frontend.organic_conversions import outcomes, paid_evidence
from frontend.organic_dashboard import measured_rows
from frontend.organic_summary import post_total
from frontend.performance import cohort, enrich, paid_rows, review
from frontend.visibility import search_totals

START, END = date(2026, 12, 7), date(2026, 12, 13)
ITEM = dict(id="item", title="Watch", external_id="123", source="facebook", campaigns=[],
            published_at="2026-12-08T10:00:00Z", url=None)


def snapshot(day, **values):
    return dict(observed_at=f"2026-12-{day}T10:00:00Z", observed_day=f"2026-12-{day}",
                api_version="v26.0", metrics=values)


def measure(platform, latest, **values):
    data = {"item": {"lifetime_snapshots": [snapshot(13, **values)], "latest_lifetime": snapshot(14, **values)}}
    before = deepcopy(data)
    row, = measured_rows([dict(ITEM, source=platform)], data, START, END, {}, "Lifetime Performance", {}, [], latest)
    assert data == before
    return row


@pytest.mark.parametrize("latest", [False, True])
@pytest.mark.parametrize("split", [None, 0, 65])
def test_facebook_scope_does_not_create_paid_delivery(latest, split):
    values = dict(post_media_view=100, reactions=1, post_total_media_view_unique=70, post_clicks=0)
    if split is not None:
        values.update(post_media_view_organic=split, breakdown="is_from_ads", post_media_view_paid=100-split)
    row = measure("facebook", latest, **values)
    assert row["Organic media views"] == split
    assert row["Likes / Reactions"] is row["Unique media viewers"] is row["Post clicks"] is None
    assert row["Total engagements"] is row["Engagement rate"] is None
    assert post_total([snapshot(13, **values)], (FB_VIEW,)) == ("—" if split is None else str(split))
    if split is None:
        assert NO_SPLIT in row["Metric notes"]
        ranked = review([enrich(row, END)] * 3, "Organic media views", cohort, "test")
        assert all(r["Group median"] is None and r["Next test"] == "Insufficient comparable data" for r in ranked)
    paid = dict(platform_daily=[], platform_coverage=True, snapshots=[snapshot(13, **values)])
    assert paid_rows(platform_scope(paid, "facebook"), "campaign", "CAD") == []
    paid["platform_daily"] = [dict(publisher_platform="facebook", campaign_id="c", ad_id="a",
                                   day=str(END), impressions=35)]
    for level in ("ad", "campaign"):
        ad, = paid_rows(platform_scope(paid, "facebook"), level, "CAD")
        assert ad["Impressions"] == 35


@pytest.mark.parametrize("latest", [False, True])
def test_instagram_media_and_mixed_aggregates_are_independent(latest):
    values = dict(source="Instagram Graph API", period="lifetime", total_interactions=3, likes=0,
                  total_likes=23, total_views=100, total_comments=4, reach=50, shares=2, saved=1)
    row = measure("instagram", latest, **values)
    assert row["Total engagements"] == 3 and row["Likes / Reactions"] == 0
    assert row["Shares"] is row["Organic reach"] is row["Saves"] is row["Comments"] is None
    assert row["Organic media views"] is row["Engagement rate"] is None
    assert measure("instagram", latest, views=0, **values)["Engagement rate"] is None
    assert measure("instagram", latest, views=15, **values)["Engagement rate"] == .2
    row = measure("instagram", latest, views=15, metric_scopes={"total_interactions": "paid"}, **values)
    assert row["Organic media views"] == 15 and row["Engagement rate"] is row["Total engagements"] is None
    assert social_metrics("instagram", snapshot(14, views=100, total_interactions=3)) == {}
    assert social_metrics("instagram", snapshot(14, **dict(values, period="day"))) == {}


def test_metric_context_and_contradictions():
    assert [metric_scope("facebook", k) for k in (FB_VIEW, "post_media_view_paid", "post_media_view", "other")] == [
        "organic", "paid", "mixed", "unknown"]
    split = {"is_from_ads": {"false": 65, "true": 35}}
    assert social_metrics("facebook", snapshot(13, post_media_view=split)) == {FB_VIEW: 65}
    assert social_metrics("facebook", snapshot(13, post_media_view=split, breakdown="is_from_ads", post_media_view_organic=70)) == {}
    assert social_metrics("facebook", snapshot(13, post_media_view={"is_from_followers": {"false": 65}})) == {}
    assert social_metrics("facebook", snapshot(13, post_media_view_organic=65, scope="mixed")) == {}
    assert social_metrics("facebook", snapshot(13, post_media_view_organic=65, source="Ads Insights")) == {}
    with pytest.raises(ValueError):
        enrich({"Organic media views": 100, "Total engagements": 10}, END)


def test_content_report_exports_only_projected_observations(monkeypatch):
    raw = snapshot(13, post_media_view=87777, reactions=76666, post_clicks=65555)
    details = dict(daily=[], snapshots=[raw], links=[], tagged_landing=[{"metrics": {"sessions": 54444}}])
    monkeypatch.setattr(reports, "call", lambda *args, **kwargs: details)
    report = reports.Report()
    reports.add_content(report, "/content", dict(items=[ITEM], campaigns=[], sources=[]), None,
                        dict(start=str(START), end=str(END)))
    markdown, extension, _ = report.export()
    assert extension == "md" and NO_SPLIT.encode() in markdown
    assert not any(value in markdown for value in (b"87777", b"76666", b"65555", b"54444"))
    assert raw["metrics"]["post_media_view"] == 87777


def test_search_missing_inputs_and_conflicting_session_origin():
    rows = article_activity([dict(report="gsc_page", metrics=dict(impressions=10, clicks=0, position=2)),
                             dict(report="gsc_page", metrics=dict(impressions=5))])
    assert search_totals(rows) == dict(impressions=15, clicks=None, ctr=None, position=None)
    for medium in ("cpc", "paid_social", "unknown"):
        segment = json.dumps(dict(sessionDefaultChannelGroup="Organic Social", sessionMedium=medium,
                                  traffic_scope="landing_sessions"))
        assert article_activity([dict(report="ga4_traffic", segment=segment, metrics=dict(sessions=99))]) == []


def test_ambiguous_tags_stale_classification_and_shop_stay_unattributed():
    tags = dict(source="facebook", medium="organic_social", campaign="okoo_organic", content="item")
    url = tracked_url("https://okoostore.com/", "Facebook", "item")
    known = owned_tags([ITEM])
    match = classify(tags, known, occurred_at=END)
    assert match["content_id"] == "123"
    assert not owned_tags([ITEM], ad_links=[{"utm": tags}])
    assert not owned_tags([ITEM], ad_links=[{"utm": dict(tags, medium="paid_social"), "destination": url}])
    assert not owned_tags([dict(ITEM, data={"links": [url + "&gclid=abc"]})])
    with pytest.raises(ValueError):
        tracked_url(url + "&fbclid=abc", "Facebook", "item")
    conflict = classify(dict(tags, medium="paid_social"), known, occurred_at=END)
    assert conflict["attribution_scope"] == "unknown"
    shop = classify(dict(source="shop", medium="referral"), known, occurred_at=END)
    data = {"coverage": [dict(source="shopify_orders", complete=True)],
            "orders": [dict(r, purchases=1, revenue=314.5) for r in (
                shop, conflict, dict(match, classification_version="legacy"), dict(match, attribution_scope="unknown"))]}
    for platform in ("Facebook", "Instagram"):
        assert outcomes(data, platform)["Shopify orders"] is None
    assert not paid_evidence({}, data, START, END)


def test_ga4_conflicting_paid_session_and_organic_manual_tags():
    dimensions = dict(sessionSource="facebook", sessionMedium="paid_social", sessionCampaignName="launch",
                      sessionManualSource="facebook", sessionManualMedium="organic_social",
                      sessionManualCampaignName="okoo_organic", sessionManualAdContent="item")
    entry, = report_rows([dict(day=END, dimensions=dimensions, metrics={"ga4_purchases": 1})], owned_tags([ITEM]))
    assert entry["attribution_scope"] == "unknown" and entry["content_id"] is None
    assert not paid_evidence({}, {"channel_ga4": [entry]}, START, END)
