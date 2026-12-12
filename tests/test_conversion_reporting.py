from datetime import date
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
import pytest
from backend.channels import classify, owned_tags
from backend.organic_links import tracked_url
from frontend.marketing_overview import show_paid_summary
from frontend.meta_ads import platform_summary
from frontend.organic_conversions import outcomes, attach
from frontend.performance import paid_rows


def test_paid_subtotal_in_overview_and_ad_csv():
    row = dict(ad_id="a", campaign_id="c", publisher_platform="instagram", day="2026-11-14",
               spend=2, website_purchases=1, website_purchase_value=314.50)
    rows = [row, dict(row, day="2026-11-15", website_purchases=None, website_purchase_value=None)]
    data = dict(platform_daily=rows, platform_coverage=True, daily=rows, coverage=True,
                account={"data":{"currency":"CAD"}}, platform_status={"state":"available","last_successful_sync":"today"})
    ad, = paid_rows(data, "ad", "CAD")
    assert ad["Purchases"] == 1 and ad["Revenue"] == 314.5
    assert ad["ROAS"] is ad["CPA"] is None
    ui = MagicMock()
    ui.columns.return_value = [MagicMock() for _ in range(3)]
    with patch("frontend.marketing_overview.st", ui), patch("frontend.marketing_overview.table") as table:
        show_paid_summary([{"Platform":"Meta Ads"}], platform_summary(data))
    ig = next(r for r in table.call_args_list[0].args[0] if r["Platform"] == "Instagram Ads")
    assert ig["Conversions"] == "1" and ig["Conversion value"] == "CAD 314.50"
    assert ig["Purchase coverage"] == "Reported subtotal" and ig["ROAS"] is None


@pytest.mark.parametrize("platform,source", [("Instagram","instagram"),("Facebook","facebook"),("Shopify Blog","shopify")])
def test_link_to_order(platform, source):
    item = dict(id="abc", external_id="123", source=source, published_at="2026-11-01")
    url = tracked_url("https://okoostore.com/products/watch?variant=9&utm_source=old#more", platform, item["id"])
    query = parse_qs(urlsplit(url).query)
    assert query["variant"] == ["9"] and url.endswith("#more")
    raw = {k[4:]: v[0] for k, v in query.items() if k.startswith("utm_")}
    tagged = classify(raw, owned_tags([item]), occurred_at="2026-11-02")
    assert tagged["content_id"] == "123"
    paid = classify(dict(raw, medium="paid_social"), owned_tags([item]), occurred_at="2026-11-02")
    assert paid["content_id"] is None
    data = dict(coverage=[dict(source=s, complete=True) for s in ("ga4_channels","shopify_orders")],
                orders=[dict(tagged, purchases=1, revenue=65, currency="CAD")],
                channel_ga4=[dict(tagged, sessions=5, ga4_purchases=1, add_to_carts=0, currency="CAD"),
                             dict(paid, sessions=10, ga4_purchases=4)])
    result = outcomes(data, platform, "123")
    assert result["Shopify orders"] == 1 and result["GA4 purchases"] == 1
    assert result["Shopify average order value"] == 65 and result["GA4 purchases / sessions %"] == 20
    assert result["Adds to cart"] == 0 and result["Engaged sessions"] is None
    assert outcomes(data, platform, "999")["Shopify orders"] is None
    data["coverage"][0]["complete"] = False
    assert outcomes(data, platform)["GA4 purchases"] is None


def test_evidence_csv_preserves_independent_claims_and_blanks():
    import csv
    import io
    from frontend.views import table
    from frontend.organic_conversions import paid_evidence
    meta = {"platform_daily": [dict(publisher_platform="instagram", day="2026-11-14",
                                     website_purchases=1, website_purchase_value=314.5, currency="CAD")]}
    tagged = {"channel": "Meta Paid — Facebook", "raw_attribution": {"source":"facebook"}, "currency":"CAD"}
    commerce = {"orders": [dict(tagged, first_order_at="2026-11-14T05:26:00Z", purchases=1, revenue=314.5)],
                "channel_ga4": [dict(tagged, day="2026-11-14", ga4_purchases=1, ga4_purchase_revenue=314.5)]}
    rows = paid_evidence(meta, commerce, date(2026,11,12), date(2026,12,11))
    with patch("frontend.views.st") as ui:
        table(rows, "paid-attribution-test.csv")
    records = list(csv.DictReader(io.StringIO(ui.download_button.call_args.kwargs["data"].decode("utf-8-sig"))))
    assert [r["Platform"] for r in records] == ["instagram", "facebook", "facebook"]
    assert all(r["Value"] == "314.5" and r["Purchases"] == "1" and not r["Campaign"] for r in records)
    assert ui.dataframe.call_args.args[0]["Platform"].tolist() == [r["Platform"] for r in records]


def test_missing_id_never_receives_platform_order():
    row = {"Platform":"Instagram", "Platform ID":None}
    attach(row, {"coverage":[dict(source="shopify_orders",complete=True)],
                 "orders":[dict(content_id="123",channel="Instagram Organic Content",purchases=2)]}, item=True)
    assert row.get("Shopify orders") is None
