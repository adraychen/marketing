from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from backend.channels import VERSION, classify
from backend.organic_scope import MEDIA
from frontend.boosts import comparison, facebook_delivery
from frontend.overview_data import (
    PAID_COLUMNS, ORGANIC_COLUMNS, MISSING, NO_LINK, store_summary, change, organic_rows,
    paid_rows, spend_totals, trend_series)
from frontend.overview import attention, compact_table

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


def commerce():
    return dict(coverage=[dict(source=k, complete=True, account="shop", timezone="America/Toronto",
                               currency="CAD", last_eligible_order=str(DAY))
                          for k in ("shopify_orders", "ga4_store", "ga4_channels")],
                orders=[dict(shop="shop", currency="CAD", purchases=0, attributed_purchases=0,
                             revenue=0, attributed_revenue=0)],
                ga4=[dict(property_id="shop", sessions=12)],
                channel_ga4=[dict(property_id="shop", sessions=12)],
                sessions_daily=[dict(day=str(START), property_id="shop", sessions=0)])


def test_store_order_boundaries_coverage_and_no_session_double_count():
    data = commerce()
    now = store_summary(data, START, END)
    assert now["last"] == DAY and now["orders"] == 0 and now["sales"] == {"CAD": 0}
    assert now["sessions"] == 12
    series = trend_series("Website sessions", START, END, data, [], now, {})
    assert series["sessions"][:2] == [0, None]
    assert change(now, now, data, data, "orders") == "Prior period 0"
    data["orders"][0].update(purchases=1, revenue=314.50)
    data["sales_daily"] = [dict(day=str(DAY), purchases=1, revenue=314.50, currency="CAD", shop="shop")]
    included = store_summary(data, DAY, END)
    assert included["orders"] == 1 and included["last"] is None
    assert trend_series("Store sales", DAY, END, data, [], included, {})["CAD"][:2] == [314.5, None]
    data["coverage"][0]["complete"] = False
    data["ga4"] = []
    missing = store_summary(data, START, END)
    assert missing["orders"] is missing["sessions"] is missing["last"] is None
    assert not missing["sales"] and change(missing, now, data, data, "sales") is None


def test_spend_counts_boost_once_and_never_mixes_currency_or_attribution():
    base = dict(Currency="CAD", Status="Imported")
    ads = [dict(base, Platform="Meta Ads", Spend=30, daily=[dict(day=str(START), spend=30)]),
           dict(base, Platform="Google Ads", Spend=5, Currency="USD")]
    placements = [dict(base, Platform="Facebook Ads", Spend=20), dict(base, Platform="Instagram Ads", Spend=10)]
    meta = dict(platform_coverage=True, ads=[{"id": "ad", "creative": {"object_story_id": "story"}}],
                platform_daily=[dict(publisher_platform="facebook", ad_id="ad", day=str(START), spend=20, currency="CAD")])
    post = {"Platform ID": "story", "Content": "Citizen", "Platform": "Facebook", MEDIA: 0}
    delivery = list(facebook_delivery(meta))
    single, = comparison([post], "Facebook", delivery * 2)
    assert single["Paid spend · selected dates"] == 20 and single["Organic media views · lifetime"] == 0
    assert comparison([dict(post, **{"Platform ID": "other"})], "Facebook", delivery) == []
    data = commerce()
    paid = classify(dict(source="facebook", medium="paid_social", campaign="promo"))
    data["orders"][0].update(paid, purchases=1, attributed_purchases=1, timezone="America/Toronto")
    session = dict(paid, sessions=7, property_id="shop", timezone="America/Toronto", ga4_purchases=3)
    data["channel_ga4"] = [session, dict(session, is_test=True), dict(session, attribution_scope="unknown"),
                           dict(session, classification_version="old")]
    totals, status = spend_totals(ads)
    assert status == "current" and totals == {"CAD": 30, "USD": 5}
    assert trend_series("Advertising spend", START, END, data, ads, {}, totals)["CAD"]["Meta Ads"][:2] == [30, None]
    rows = paid_rows(ads, placements, meta, data)
    assert list(rows[0]) == list(PAID_COLUMNS) and len(rows) == 3
    assert rows[0]["Tracked website sessions"] == "7" and rows[0]["Verified attributed orders"] == "1"
    assert rows[1]["Verified attributed orders"] == MISSING
    assert spend_totals([dict(base, Status="Partial coverage", Spend=0)])[0] == {}
    assert paid_rows(ads, placements, dict(meta, platform_coverage=False), data)[0]["Platform"] == "Meta Ads"


def test_publications_once_and_older_content_can_drive_verified_activity():
    item = dict(external_id="a", source="facebook", published_at="2026-11-15T05:00:00Z")
    catalog = dict(items=[item, item, dict(item, external_id="b", published_at="2026-11-15T04:59:59Z")],
                   sources=[dict(source=s, status="succeeded") for s in ("facebook", "instagram", "shopify")])
    data = commerce()
    activity = dict(channel="Facebook Organic Content", classification_version=VERSION, attribution_scope="organic",
                    content_id="b", timezone="America/Toronto", property_id="shop", currency="CAD", sessions=5)
    data["channel_ga4"] = [activity, dict(activity, attribution_scope="paid"), dict(activity, is_owner=True)]
    data.update(enquiries=[dict(source="facebook", count=1)], tracking=[])
    rows, state, enquiries, gaps, _ = organic_rows(catalog, {}, data, START, END)
    assert all(tuple(r) == ORGANIC_COLUMNS for r in rows) and len(rows) == 3
    assert rows[0]["Content published"] == "1" and rows[0]["Tracked website sessions"] == "5"
    assert rows[1]["Tracked website sessions"] == NO_LINK
    assert rows[2]["Channel"] == "Shopify Blog"
    assert state == "partial" and enquiries == ["Facebook 1"] and gaps == ["Facebook"]
    with patch("frontend.overview.st.html") as html:
        compact_table(ORGANIC_COLUMNS, [dict(rows[0], payload="private", Channel="<unsafe>")])
        content = html.call_args.args[0]
        assert content.count("<td ") == 5 and "private" not in content and "&lt;unsafe&gt;" in content


def test_attention_does_not_treat_zero_or_outside_order_as_an_error():
    data = commerce()
    now = store_summary(data, START, END)
    assert not attention(now, "current", "current", [], [], data)
    assert len(attention(dict(now, shop="partial", ga="unavailable"), "partial", "partial", ["Facebook"], ["Facebook"], {})) == 3
