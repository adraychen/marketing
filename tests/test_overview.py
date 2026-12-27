from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from backend.channels import VERSION
from backend.organic_scope import MEDIA
from frontend.boosts import comparison, facebook_delivery
import pytest
from fastapi.encoders import jsonable_encoder

from backend import overview as ov, overview_paid as ads, shopify_sessions
from backend.connectors.content import ContentError
from frontend.overview_data import ORGANIC_COLUMNS, card_value
from frontend.overview import compact_table, figure

START, END = date(2026, 11, 15), date(2026, 12, 14)
DAY = START - timedelta(days=1)


def test_live_summary_preserves_detail_response_and_only_adds_overview_coverage_on_request():
    from backend import main
    with patch.object(main, "MODE", "live"), patch.object(
            main.content_repository, "organic_summary", return_value=["article"]), patch.object(
            main.content_repository, "social_coverage", return_value=["post"]) as coverage:
        assert main.organic_summary("org", START, END) == {"rows": ["article"]}
        coverage.assert_not_called()
        assert main.organic_summary("org", START, END, overview=True) == {
            "rows": ["article"], "social": ["post"]}
        coverage.assert_called_once_with("org", START, END)


def test_coverage_follows_verified_history_per_metric_without_exposing_lifetime_counts():
    from backend import content_repository
    db = MagicMock()
    item = dict(source="instagram", external_id="i", api_version="v26.0")
    db.__enter__.return_value.fetchall.return_value = [
        dict(item, observed_at="2026-12-14T10:00:00Z", metrics={
            "source": "Instagram Graph API", "total_views": 99, "total_interactions": 3}),
        dict(item, observed_at="2026-12-13T10:00:00Z", metrics={
            "source": "Instagram Graph API", "views": 0})]
    with patch.object(content_repository, "database", return_value=db):
        record, = content_repository.social_coverage("org", START, END)
    assert record["verified"] == ["total_interactions", "views"]
    assert "metrics" not in record


def test_boost_delivery_is_identified_only_on_a_unique_media_id():
    meta = dict(platform_coverage=True, ads=[{"id": "ad", "creative": {"object_story_id": "story"}}],
                platform_daily=[dict(publisher_platform="facebook", ad_id="ad", day=str(START), spend=20, currency="CAD")])
    post = {"Platform ID": "story", "Content": "Citizen", "Platform": "Facebook", MEDIA: 0}
    delivery = list(facebook_delivery(meta))
    single, = comparison([post], "Facebook", delivery * 2)
    assert single["Paid spend · selected dates"] == 20 and single["Organic media views · lifetime"] == 0
    assert comparison([dict(post, **{"Platform ID": "other"})], "Facebook", delivery) == []


def shop_data():
    return dict(coverage=[dict(source=k, account="shop", timezone="America/Toronto", currency="CAD",
                              start_day=DAY, end_day=END, complete=False, last_eligible_order=DAY)
                          for k in ("shopify_orders", "ga4_store", "ga4_channels")],
                sales_daily=[dict(day=DAY, shop="shop", purchases=1, currency="CAD", revenue=314.5)],
                human_daily={DAY: 7, START: 0},
                sessions_daily=[dict(day=DAY, property_id="shop", sessions=999),
                                dict(day=DAY, property_id="wrong", sessions=90),
                                dict(day=START, property_id="shop", sessions=0)],
                channel_ga4=[dict(property_id="shop", sessions=7)])


@pytest.mark.parametrize("first,orders", [(date(2026, 9, 17), 1), (date(2026, 11, 1), 1),
                                         (DAY, 1), (START, 0), (END, 0)])
def test_order_dates_even_when_latest_sync_failed(first, orders):
    data = shop_data()
    report = ov.build(first, END, False, {}, {"shopify_orders": {"status": "failed"}}, data, [], [])
    assert report["values"]["orders"] == orders
    assert report["values"]["sales"] == orders * 314.5
    assert report["statuses"][0]["stale"]
    assert sum(v for v in report["daily"]["orders"] if v is not None) == orders
    assert report["prior"] == {}
    if first < DAY:
        assert report["daily"]["sales"][0] is None
        assert report["statuses"][0]["coverage"] == "Partial"
    if orders == 0:
        assert card_value(report, "blended") == "N/A" and report["last"] == DAY


def test_historical_records_outside_rolling_coverage_and_unknown_empty_dates():
    data = shop_data()
    data["coverage"][0].update(start_day=START)
    v, daily, complete = ov.store(data, ov.calendar(DAY, END))
    assert v["sales"] == 314.5 and not complete["orders"]
    assert daily["visits"][:3] == [7, 0, None] and v["visits"] == 7
    assert ov.store(data, [DAY - timedelta(days=1)])[0]["orders"] is None
    data["sales_daily"][0]["currency"] = "USD"
    assert ov.store(data, [DAY])[0]["sales"] is None


def account(platform, cost, clicks=3, impressions=25, conversions=1):
    return dict(platform=platform, first=DAY, last=END, coverage_days=[str(DAY)], currency="CAD", zone="America/Toronto",
                rows=[dict(ad_id="ad", day=DAY, spend=cost, clicks=clicks, impressions=impressions,
                           conversions=conversions)])


def delivery():
    meta = account(ads.META, 30, 5, 50)
    meta.update(placement_state=dict(state="available", start=str(DAY), end=str(DAY)),
                parts=[dict(meta["rows"][0], publisher_platform="facebook", spend=21, impressions=20, clicks=4),
                       dict(meta["rows"][0], publisher_platform="instagram", spend=9, impressions=30, clicks=1)])
    return [account(ads.GOOGLE, 10, 10, 100), meta, account(ads.REDDIT, 5), account(ads.GPT, 10, 2)]


def test_one_paid_grain_weighted_ratios_compatible_kpis_and_plot_values():
    data = ov.build(DAY, DAY, False, {}, {}, shop_data(), delivery(), [])
    total = data["paid"][-1]
    assert total["spend"] == 55 and total["clicks"] == 20 and total["impressions"] == 200
    assert total["ctr"] == .1 and total["cpc"] == 2.75 and total["conversions"] is None
    assert [r["platform"] for r in data["paid"]][1:3] == [ads.FACEBOOK, ads.INSTAGRAM]
    assert data["paid"][1]["cpa"] == 21
    assert data["values"] == dict(sales=314.5, orders=1, spend=55, visits=7, blended=55, conversion=1/7)
    assert card_value(data, "blended") == "CAD 55.00"
    assert card_value(data, "conversion") == "14.286%"
    for key, unit in (("visits", "Sessions"), ("sales", "CAD"), ("orders", "Orders"), ("spend", "CAD")):
        fig = figure(jsonable_encoder(data), key)
        assert fig.layout.yaxis.title.text == unit and sum(fig.data[0].y) == data["values"][key]
        if key == "spend":
            assert sum(t.y[0] for t in fig.data[1:]) == data["values"][key]


def test_unreconciled_placements_fall_back_once_and_incompatible_spend_is_excluded():
    inputs = delivery()
    inputs[1]["parts"][0]["spend"] += .01
    inputs[0]["currency"] = "USD"
    result = ads.performance(inputs, [DAY, START])
    assert result["spend"] == 45 and result["series"]["Total"] == [45, None]
    assert result["table"][1]["platform"] == ads.META and result["table"][1]["spend"] == 30
    assert not result["complete"] and result["table"][-1]["cpc"] is None
    assert ads.performance([], [DAY])["spend"] is None
    assert ads.performance([account(ads.GOOGLE, 0)], [DAY])["spend"] == 0
    assert ads.performance([account(ads.GOOGLE, None)], [DAY])["spend"] is None


def test_only_matched_organic_samples_and_verified_tagged_activity():
    data = shop_data()
    data["coverage"][2]["complete"] = True
    activity = dict(channel="Facebook Organic Content", classification_version=VERSION, attribution_scope="organic",
                    content_id="older", timezone="America/Toronto", property_id="shop", currency="CAD", sessions=5)
    data["channel_ga4"] = [activity, dict(activity, attribution_scope="paid"), dict(activity, is_owner=True)]
    samples = [dict(source="facebook"), dict(source="instagram", samples={
        "views": (5, 1), "total_interactions": (9, 1), "total_views": (10, 1), "total_likes": (3, 1), "total_comments": (0, 1)})]
    rows, _ = ov.organic(data, samples, {}, {}, [DAY])
    assert rows[0]["posts"] == 1 and rows[0]["visits"] == 5 and rows[0]["views"] is None
    assert rows[1]["engagement"] == .3 and rows[1]["reach"] is None
    samples[1]["samples"]["total_views"] = (10, 2)
    assert ov.organic(data, samples, {}, {}, [DAY])[0][1]["engagement"] is None
    del samples[1]["samples"]["total_views"]
    assert ov.organic(data, samples, {}, {}, [DAY])[0][1]["interactions"] == 3


def test_compact_table_escapes_untrusted_text_and_hides_extra_fields():
    with patch("frontend.overview.st.html") as html:
        row = dict.fromkeys(ORGANIC_COLUMNS, "—")
        compact_table(ORGANIC_COLUMNS, [dict(row, payload="private", Platform="<unsafe>")])
        content = html.call_args.args[0]
        assert content.count("<td ") == 8 and "private" not in content and "&lt;unsafe&gt;" in content


def test_shopify_funnel_rejects_missing_duplicates_and_wrong_counts():
    day = dict(day=str(DAY), sessions="5", sessions_that_completed_checkout="1")
    assert shopify_sessions.validate([day], DAY, DAY) == {DAY: (5, 1)}
    for rows in ([], [day, day], [dict(day, sessions="0")], [dict(day, sessions=None)]):
        with pytest.raises(ContentError):
            shopify_sessions.validate(rows, DAY, DAY)


def test_human_only_and_export_gaps():
    from frontend.overview_data import visits_csv
    data = shop_data()
    result = ov.build(DAY, END, True, {}, {}, data, [], [])
    assert result["values"]["conversion"] is None
    assert "Total,7," in visits_csv(result) and "N/A" in visits_csv(result)
    del data["human_daily"]
    assert ov.store(data, [DAY])[0]["visits"] is None


def test_same_observation_is_not_summed_over_daily_snapshots():
    db = MagicMock()
    item = dict(source="instagram", external_id="i", api_version="v26.0")
    db.fetchall.return_value = [
        dict(item, observed_at="2026-12-14T10:00:00Z", metrics={
            "source": "Instagram Graph API", "total_views": 99, "total_interactions": 3}),
        dict(item, observed_at="2026-12-13T10:00:00Z", metrics={
            "source": "Instagram Graph API", "views": 0, "total_interactions": 1})]
    result = ov.content_repository.social_coverage("org", START, END, cursor=db, samples=True)
    row = ov.organic({}, result, {}, {}, [START, END])[0][1]
    assert row["posts"] == 1 and row["views"] == 0 and row["interactions"] == 3
    assert row["engagement"] is None and row["visits"] is None


def test_lifetime_uses_first_import_even_beyond_detail_limit_and_no_comparison():
    old = date(2021, 1, 2)
    data = shop_data()
    db = MagicMock()
    with patch.object(ov, "database", return_value=db), patch.object(
            ov, "history", return_value={"Reddit Ads": (old, END)}), patch.object(
            ov, "runs", return_value={}), patch.object(ov.commerce, "summary", return_value=data) as summary, patch.object(
            ov.content_repository, "social_coverage", return_value=[]), patch.object(ads, "accounts", return_value=[]):
        result = ov.report("org", None, END)
    assert summary.call_args.args == ("org", old, END)
    assert result["days"][0] == old and result["days"][-1] == END and not result["prior"]
    assert result["values"]["orders"] == 1 and result["values"]["blended"] is None


def test_preceding_equal_window_requires_both_periods_and_preserves_zero():
    from datetime import datetime, timezone
    data = shop_data()
    latest = {k: dict(status="succeeded", success=datetime.now(timezone.utc)) for k in ("shopify_orders", "shopify_human_sessions")}
    r = ov.build(START, START, False, {}, latest, data, [], [])
    assert r["prior"] == {"orders": 1, "sales": 314.5, "visits": 7}
    assert r["values"]["visits"] == 0 and r["values"]["conversion"] is None
    assert r["statuses"][0]["state"] == "Current and complete"
    latest["shopify_human_sessions"]["status"] = "failed"
    r = ov.build(START, START, False, {}, latest, data, [], [])
    assert r["statuses"][1]["state"] == "Available but stale"
    assert r["values"]["visits"] == 0 and "visits" not in r["prior"]
    assert card_value(r, "conversion") == "Unavailable"


def test_session_worker_appends_once_and_flags_changed_observations():
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date()
    day = today - timedelta(days=1)
    db = MagicMock()
    cur = db.__enter__.return_value
    cur.fetchone.return_value = {"timezone": "UTC"}
    stored = dict(day=day, sessions=30, completed=1)
    cur.fetchall.return_value = [stored]
    response = {"shop": dict(ianaTimezone="UTC", createdAt=f"{day}T00:00:00Z", myshopifyDomain="example"),
                "shopifyqlQuery": dict(parseErrors=[], tableData=dict(rows=[
                    dict(day=str(day), sessions="30", sessions_that_completed_checkout="1")]))}
    with patch.object(shopify_sessions, "database", return_value=db), patch.object(
            shopify_sessions, "shopify_query", return_value=response), patch.object(shopify_sessions, "execute_values") as write:
        assert shopify_sessions.sync(None, "org", "example", "", 7) == 1
        assert "do nothing" in write.call_args.args[1]
        stored["sessions"] = 31
        with pytest.raises(ContentError, match="revised"):
            shopify_sessions.sync(None, "org", "example", "", 7)


def test_overview_keeps_combined_and_split_samples_independent():
    from frontend.overview_data import organic_details, organic_rows
    db = MagicMock()
    item = dict(source="facebook", external_id="f", api_version="v26.0")
    db.fetchall.return_value = [
        dict(item, observed_at="2026-12-14T10:00:00Z", metrics={
            "post_media_view": 12, "reactions": 2, "post_clicks_by_type": {"link clicks": 0},
            "availability": {"post_media_view": "Reported", "post_clicks_by_type": "Reported",
                             "reactions": "Reported via reactions by type", "shares": "No data returned"}}),
        dict(item, observed_at="2026-12-13T10:00:00Z", metrics={
            "shares": 1, "availability": {"shares": "Reported"}, "breakdown": "is_from_ads",
            "post_media_view_organic": 6, "post_media_view_paid": 4, "ad_segments": {"non_ad": 6, "ad": 4}}),
        dict(item, external_id="g", observed_at=None, metrics=None)]
    samples = ov.content_repository.social_coverage("org", START, END, cursor=db, samples=True)
    row = ov.organic({}, samples, {}, {}, [START, END])[0][0]
    assert (row["views"], row["organic_views"], row["paid_views"]) == (12, 6, 4)
    assert "shares" not in row and row["interactions"] is row["engagement"] is None
    assert "Reactions 2 (1 of 2 posts)" in organic_details(row)
    display = next(organic_rows({"organic": [row]}))
    assert "Link clicks 0 (1 of 2 posts)" in organic_details(row) and display["Interactions"] == "N/A"


def test_overview_rates_use_only_matched_subset_and_paid_preserves_zero():
    from frontend.overview_data import paid_rows
    samples = [dict(source="instagram", samples={"total_views": (10, 1), "total_likes": (2, 1), "total_comments": (0, 1)}),
               dict(source="instagram", samples={"total_views": (90, 2), "total_likes": (2, 1), "total_comments": (1, 1)})]
    row = ov.organic({}, samples, {}, {}, [DAY])[0][1]
    assert row["views"] == 100 and row["interactions"] == 5
    assert row["engagement"] == .2 and row["coverage"]["engagement"] == 1
    paid = ov.paid.metrics("Test", [dict(clicks=0)], True)
    display = next(paid_rows({"paid": [paid]}))
    assert display["Clicks"] == "0" and display["Impressions"] == display["CTR"] == "N/A"
