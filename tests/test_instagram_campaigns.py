from unittest.mock import Mock
from backend.instagram_account import attribution
from backend.instagram_campaigns import delivery, SOURCE, EFFECTIVE


def test_direct_categories_only():
    data = {"value": 149, "breakdowns": [{"dimension_keys": ["media_product_type"],
            "results": [{"dimension_values": ["AD"], "value": 149},
                        {"dimension_values": ["REELS"], "value": 15}]}]}
    split = attribution(data)
    assert split["Paid"] == 149 and split["Organic"] is None
    assert "REELS 15" in split["Media breakdown"]
    assert attribution({})["Paid"] is None
    data["breakdowns"][0]["results"][0]["value"] = 0
    assert attribution(data)["Paid"] == 0


def test_ad_grain_and_exact_match():
    row = dict(ad_id="1", campaign_id="2", day="2026-12-10", spend=1.23, impressions=7,
               clicks=0, publisher_platform="instagram")
    report = {"platform_daily": [row, dict(row, day="2026-12-11", clicks=None),
                                 dict(row, publisher_platform="facebook"), dict(row, ad_id="3")],
              "ads": [dict(id=i, campaign_id="2", creative={"id": "88"}) for i in ("1", "3")]}
    reader = Mock()
    reader.get.return_value = {"88": {"id": "88", SOURCE: "999", EFFECTIVE: "777"}}
    rows = delivery(report, {"777": "original"}, reader)
    assert len(rows) == 2 and rows[0]["Spend"] == 2.46 and rows[0]["Impressions"] == 14
    assert rows[0]["Ad clicks"] is None and rows[1]["Ad clicks"] == 0
    assert rows[0]["Original URL"] == "original"
    assert reader.get.call_args.args[1]["ids"] == "88"
    assert delivery(report, {"77": "wrong"}, reader)[0]["Catalog match"] == "Outside original catalog"
    assert delivery(report, {}, None)[0]["Catalog match"] == "Creative unavailable"
