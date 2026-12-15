"""Scope, observation coverage and manual attribution boundaries."""
from datetime import date
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend import channel_data, main
from backend.channels import owned_tags, classify
from backend.organic_followup import Enquiry, link_tags, verified_counts
from backend.organic_links import product_link
from backend.organic_scope import MEDIA, VIDEO, instagram_period, projected_details, social_metrics
from frontend.organic_dashboard import measured_rows
from frontend.organic_conversions import outcomes
from frontend.organic_platform import platform_row, cohort_metadata
from frontend.performance import enrich

START, END = date(2026, 12, 7), date(2026, 12, 13)
POST = dict(source="facebook", external_id="post", title="Citizen", id="abc",
            published_at="2026-12-07T09:00:00Z", campaigns=[])
IG = dict(POST, source="instagram")
URL = "https://okoostore.com/products/citizen-watch?variant=124&discount=VIP&color=rose#size"
STAMP = "2026-12-13T20:02:00Z"


def snapshot(stamp=STAMP, **values):
    return {"observed_at": stamp, "api_version": "v26.0", "metrics": values}


def test_projection_removes_totals_before_stale_clients_or_cached_rows_can_read_them():
    mixed = snapshot(post_media_view=100, reactions=1, post_clicks=11, post_media_view_organic=30)
    assert social_metrics("facebook", mixed) == {}
    split = snapshot(post_media_view=100, post_media_view_organic=30, post_media_view_paid=70,
                     breakdown="is_from_ads", ad_segments={"non_ad": 30, "ad": 70})
    assert social_metrics("facebook", split) == {"post_media_view_organic": 30}
    assert social_metrics("facebook", dict(split, api_version=None)) == {}
    assert social_metrics("facebook", dict(split, observed_at=None)) == {}
    raw = dict(source="facebook", metadata={}, links=[], snapshots=[mixed, split], history=[split])
    safe = projected_details(raw, END)
    assert "post_media_view" not in safe["snapshots"][0]["metrics"]
    assert "post_media_view_paid" not in safe["latest_lifetime"]["metrics"]
    assert "history" not in safe and mixed["metrics"]["post_media_view"] == 100
    assert safe["latest_lifetime"]["metrics"]["post_media_view_organic"] == 30
    assert social_metrics("facebook", safe["latest_lifetime"]) == {"post_media_view_organic": 30}
    assert measured_rows([POST], {"abc": safe}, START, END, {}, "Lifetime Performance", {}, [])[0][MEDIA] == 30
    with pytest.raises(ValueError):
        enrich({"Performance scope": "Organic only", "Reporting policy": "old", MEDIA: 100}, END)


def test_historical_and_latest_independent_fields_freshness_and_zero_revision():
    source = "Instagram Graph API"
    before = snapshot(source=source, views=10, total_interactions=2)
    midnight = snapshot("2026-12-14T04:59:59Z", source=source, views=0, total_interactions=3)
    failed = snapshot("2026-12-14T05:00:00Z", source=source, availability={"views": "API request failure"},
                      total_interactions=4)
    history = [failed, midnight, before]
    safe = projected_details(dict(source="instagram", metadata={}, links=[], history=history, snapshots=[]), END)
    website = {"coverage": [dict(source="ga4_channels", complete=True, collected_at="2026-12-15T15:00:00Z")]}
    runs = [dict(source="instagram_insights", status="partial", finished_at="2026-12-14T05:00:01Z",
                 last_success_at=STAMP)]
    def render(latest):
        return measured_rows([IG], {"abc": safe}, START, END, {}, "Lifetime Performance", website, runs, latest)[0]
    historical, latest = render(False), render(True)
    assert historical[MEDIA] == 0 and historical["Total engagements"] == 3
    assert historical["Newer observation (UTC)"].hour == 5
    assert "decreased from 10" in historical["Metric notes"]
    assert latest[MEDIA] == 0 and latest["Total engagements"] == 4
    assert latest["Engagement rate"] is None and "older observation" in latest["Metric notes"]
    assert latest[MEDIA + " observed (UTC)"].hour == 4
    assert latest["Total engagements observed (UTC)"].hour == 5
    assert latest["Observed at (UTC)"] is None
    assert latest["Social last successful sync (UTC)"] == STAMP and latest["Link clicks status"] == "Not applicable"
    assert cohort_metadata([latest], END, True)["Last verified post measurement (UTC)"].startswith("2026-12-14T05")
    safe["organic_policy"] = "old"
    assert render(True)[MEDIA] is None


def test_page_activity_is_not_post_exposure_or_account_reach():
    record = dict(page_id="p", metric="page_video_views_organic", basis="day", day=str(END),
                  value=5, collected_at=STAMP, api_version="v26.0", reporting_offset="-08:00")
    page = dict(page=[record, dict(record, metric="page_media_view", value=100)])
    facebook, series = platform_row("Facebook", [POST], {}, page, [], START, END, {}, {})
    cached, _ = platform_row("Instagram", [IG], {}, page, [], START, END, {}, {}, {"Views": 15})
    assert cached[MEDIA] is None
    account = {"insights": [{"Metric": "Views", "API metric": "views", "Organic": 15, "Account": "@ig",
                            "Graph API version": "v26.0", "Observed UTC": STAMP, "Start": str(START),
                            "End": str(END), "Distribution breakdown": "media_product_type"}]}
    ig, _ = platform_row("Instagram", [IG], {}, page, [], START, END, {}, {}, account)
    assert facebook[VIDEO] == series[VIDEO][str(END)] == 5
    assert facebook[MEDIA] is ig[VIDEO] is None and ig[MEDIA] == 15
    assert "Views / Impressions" not in facebook and "1/7 days" in facebook["Social coverage"]
    assert facebook["Social last observation (UTC)"].startswith("2026-12-13")
    assert instagram_period([{"Metric": "Accounts reached", "Value": 50, "Paid": 40, "Organic": 10}], START, END) == {}
    post, = measured_rows([POST], {}, START, END, {}, "Lifetime Performance", {}, [])
    assert VIDEO not in post and post[MEDIA] is None


def test_registered_link_to_ga4_import_and_shopify_eligibility():
    link = product_link(URL, "Facebook", "abc", "citizen")
    other = product_link(URL, "Instagram", "abc", "citizen")
    assert link_tags(link) != link_tags(other) and link.endswith("#size")
    parsed = parse_qs(urlsplit(link).query)
    assert [parsed[k][0] for k in ("variant", "discount", "color")] == ["124", "VIP", "rose"]
    tags = dict(zip(("source", "medium", "campaign", "content"), link_tags(link)))
    states = []
    item = dict(POST, registered=[link])
    registry = owned_tags([item], states=states)
    assert states[0]["state"] == "Tracking configured"
    assert "abc" in tags["content"] and tags["campaign"] == "okoo_organic_citizen"
    dimensions = ["20261213", *link_tags(link)[:3], *link_tags(link), "(not set)"]
    def reply(req):
        return httpx.Response(200, json={"metadata": {"timeZone": "America/Toronto", "currencyCode": "CAD"},
            "rows": [{"dimensionValues": [{"value": v} for v in dimensions],
                      "metricValues": [{"value": str(v)} for v in [5, 4, 3, 2, 1, 80, 3]]}]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client, patch.object(channel_data, "google_headers", return_value={}):
        daily, _ = channel_data.collect(client, "test", "America/Toronto", START, END)
    data = {"tracking": states, "coverage": [{"source": k, "complete": True} for k in ("ga4_channels", "shopify_orders")]}
    assert outcomes(data, "Facebook", "post")["GA4 attribution"] == "Tracking configured but no matched activity"
    data["channel_ga4"] = channel_data.report_rows(daily, registry, "America/Toronto")
    data["orders"] = [dict(classify(tags, registry, occurred_at=END), purchases=1, revenue=80)]
    result = outcomes(data, "Facebook", "post")
    assert [result[k] for k in ("Tagged sessions", "Product views", "Adds to cart", "Checkouts", "GA4 purchases")] == [5, 4, 3, 2, 1]
    assert result["Shopify orders"] == 1 and result["Shopify revenue"] == 80 and "Sales" not in result
    for blocked in (owned_tags([item], [{"utm": dict(tags, medium="paid_social")}]),
                    owned_tags([item, dict(item, external_id="other", id="other")])):
        assert classify(tags, blocked, occurred_at=END)["content_id"] is None
    for key in ("okoo_test", "okoo_owner"):
        assert classify(dict(tags, term=key), registry, occurred_at=END)["content_id"] is None
    with pytest.raises(ValueError):
        product_link(URL.replace("#size", "&utm_medium=cpc"), "Facebook", "abc")


def test_conversations_deduplicated_unknown_origins_preserved_and_no_synthetic_orders():
    record = dict(platform="instagram", conversation="DM1", enquiry_date=END, model="TSUYOSA",
                  category="Price", is_test=False, status="Purchased", evidence="Confirmed unpaid conversation", genuine=True)
    entry = Enquiry(**record)
    assert entry.item_id is None
    for change in (dict(genuine=False), dict(evidence="Contact click"), dict(evidence="Verified organic post referral")):
        with pytest.raises(ValidationError):
            Enquiry(**{**record, **change})
    counts = verified_counts([record, dict(record, conversation="dm1"), dict(record, conversation="2", is_test=True),
                              dict(record, conversation="3", evidence="Unknown or profile DM"),
                              dict(record, conversation="4", evidence="Paid or conflicting evidence")])
    result = outcomes({"enquiries": counts}, "Instagram")
    assert result["Verified organic enquiries"] == 1 and result["Shopify orders"] is None
    assert outcomes({"enquiries": counts}, "Instagram", "post")["Verified organic enquiries"] is None


def test_manual_records_admin_only(monkeypatch):
    monkeypatch.setattr(main, "MODE", "live")
    main.app.dependency_overrides[main.member] = lambda: {"role": "viewer"}
    try:
        client = TestClient(main.app)
        assert client.get("/orgs/test/content/enquiries", params={"start": START, "end": END}).status_code == 403
        assert client.post("/orgs/test/content/product-links", json={}).status_code == 403
    finally:
        main.app.dependency_overrides.pop(main.member)


def test_admin_can_copy_link_and_record_profile_dm_without_attributing_it_to_selected_post():
    from streamlit.testing.v1 import AppTest

    requests = []
    def api(path, method="GET", payload=None, **kwargs):
        if method == "POST":
            requests.append((path, payload))
            return {"url": URL}
        return []

    with patch("frontend.enquiries.call", api):
        demo = ("from frontend.enquiries import tools\nfrom datetime import date\n"
                f"tools('/orgs/test', [{POST!r}], 'abc', 'Facebook', date(2026,12,7), date(2026,12,13), True, {{}})")
        app = AppTest.from_string(demo, default_timeout=20).run()
        app.text_input[0].set_value(URL)
        app.button[0].click().run()
        assert app.code[0].value == URL and requests[0][1]["item_id"] == "abc"
        app.checkbox[0].check().run()
        next(e for e in app.text_input if e.label == "Conversation reference").set_value("test-dm")
        next(e for e in app.text_input if e.label == "Model or variant requested").set_value("TSUYOSA")
        for field in app.checkbox[1:]:
            field.check()
        next(b for b in app.button if b.label == "Save enquiry").click().run()
        assert not app.exception
        path, data = requests[-1]
        assert path.endswith("/enquiries") and data["is_test"] and data["genuine"]
        assert data["item_id"] is None and data["evidence"] == "Unknown or profile DM"
