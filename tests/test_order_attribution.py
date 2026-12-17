from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from backend import commerce, order_attribution as attribution, overview, overview_paid


@pytest.mark.parametrize("report,expected", [
    ({"marketing_channel": "meta_ads", "referring_channel": "instagram", "traffic_type": "paid",
      "utm_source": "facebook", "utm_medium": "paid_social"}, ("Instagram", "Paid")),
    ({"referring_channel": "instagram"}, ("Instagram", "Unspecified")),
    ({"referring_channel": "facebook"}, ("Facebook", "Unspecified")),
    ({"referring_channel": "facebook", "traffic_type": "organic"}, ("Facebook", "Organic")),
    ({"referring_channel": "instagram", "traffic_type": "organic"}, ("Instagram", "Organic")),
    ({"marketing_channel": "direct"}, ("Direct", "Direct")),
    ({"marketing_channel": "unknown"}, ("Unattributed", "Unknown")),
    ({"marketing_channel": "google_ads"}, ("Google Ads", "Paid")),
    ({"marketing_channel": "reddit_ads"}, ("Reddit Ads", "Paid")),
    ({"marketing_channel": "chatgpt_ads"}, ("ChatGPT Ads", "Paid")),
    ({"referring_channel": "new_network"}, ("New Network", "Unspecified")),
    ({}, ("Unattributed", "Unknown")),
])
def test_shopify_classification(report, expected):
    assert attribution.classify(report, {}, {}) == expected


def test_visit_precedes_utm_and_missing_journey_is_safe():
    assert "customerJourneySummary" not in commerce.ORDERS_QUERY
    assert attribution.classify({}, {"lastVisit": {"source": "Instagram"}},
                                {"source": "facebook", "medium": "paid_social"}) == ("Instagram", "Paid")
    assert attribution.classify({}, {}, {"medium": "paid_social"}) == ("Unattributed", "Unknown")


def test_order_totals_include_unknown_and_only_selected_dates():
    day = date(2026, 11, 14)
    shop = dict(account="a", source="shopify_orders", start_day=day, end_day=day, currency="CAD")
    row = dict(shop="a", day=day, currency="CAD", revenue=Decimal("314.50"), purchases=1)
    data = dict(coverage=[shop], sales_daily=[dict(row, channel_key=("Instagram", "Paid")),
                dict(row, revenue=Decimal("4.99")), dict(row, shop="other"), dict(row, day=date(2026, 11, 15))])
    values = overview.store(data, [day])[0]
    result = attribution.summarize(data, shop, [day], values)
    assert result["coverage"] == .5
    assert sum(r["orders"] for r in result["rows"]) == values["orders"] == 2
    assert float(sum(r["sales"] for r in result["rows"])) == values["sales"] == 319.49


def test_report_duplicate_and_journey_failure(monkeypatch):
    db = MagicMock()
    db.return_value.__enter__.return_value.fetchall.return_value = [
        dict(order_id="gid://shopify/Order/1", day=date(2026, 11, 14))]
    monkeypatch.setattr(attribution, "database", db)
    row = dict(order_id="1", orders__last_non_direct_click="1", referring_channel="instagram")
    monkeypatch.setattr(attribution, "report_rows", lambda *args: [row, row])
    monkeypatch.setattr(attribution, "shopify_query", MagicMock(side_effect=ValueError))
    save = MagicMock()
    monkeypatch.setattr(attribution, "save", save)
    assert attribution.sync(None, "org", "shop", "token") == (1, False)
    save.assert_called_once()


def test_meta_purchase_subtotal_does_not_invent_cpa():
    row = dict(conversions=1, spend=5, attribution_setting="7d_click")
    result = overview_paid.metrics(overview_paid.INSTAGRAM, [row, dict(row, conversions=None)], False)
    assert result["conversions"] == 1 and result["partial_purchases"] and result["cpa"] is None
    assert overview_paid.metrics(overview_paid.FACEBOOK, [dict(row, conversions=None)], True)["conversions"] is None
