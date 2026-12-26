from datetime import date
from unittest.mock import MagicMock

import pytest
from backend import meta_accounts as policy, meta_ads, meta_performance as perf, meta_spend_audit as audit


def test_verified_mapping_needs_source_and_parents():
    ad = dict(id=policy.INSTAGRAM_BOOST, account_id=policy.SECONDARY,
              campaign_id=policy.APPROVED[policy.INSTAGRAM_BOOST][0],
              adset_id=policy.APPROVED[policy.INSTAGRAM_BOOST][1],
              creative={"source_instagram_media_id":policy.REVIEWED_INSTAGRAM_SOURCE})
    for campaign,expected in (({},1),({"boosted_object_id":"another"},2),
                              ({"boosted_object_id":policy.REVIEWED_INSTAGRAM_SOURCE},1)):
        info = perf.creative_info(ad,set())
        perf.classify_promotion(ad,campaign,info)
        assert info["kind"] == perf.TYPES[expected]
    for variant in (dict(ad,creative={}),dict(ad,adset_id="changed")):
        info = perf.creative_info(variant,set())
        perf.classify_promotion(variant,{},info)
        assert info["kind"] == perf.TYPES[2]


def test_existing_post_and_name_never_suffice():
    ad = dict(name="Boosted Post",creative={"object_story_id":"123_456"})
    info = perf.creative_info(ad,{"123_456"})
    assert info["kind"] == perf.TYPES[2]
    perf.classify_promotion(ad,{"boosted_object_id":"456"},info)
    assert info["kind"] == perf.TYPES[1]


def test_truncation_preserves_prior_data():
    cur = MagicMock()
    cur.fetchall.return_value = [{"data":dict(day="2026-11-01",ad_id="1",spend=4)}]
    with pytest.raises(meta_ads.MetaAdsError):
        meta_ads.retain_snapshot(cur,"org","aid","first","end",[],None)
    assert cur.execute.call_count == 1


def test_independent_controls_and_placements(monkeypatch):
    calls = []
    def rows(reader,path,params):
        calls.append(params)
        assert "filtering" not in params
        return []
    monkeypatch.setattr(audit.Reader,"rows",rows)
    monkeypatch.setattr(audit.Reader,"get",lambda *args:dict(account_id=policy.PRIMARY,currency="CAD",timezone_name="America/Toronto"))
    result = audit.collect(None,dict(account_id=policy.PRIMARY,version="v26.0"),date(2026,12,25))
    assert not result["errors"]
    assert {c["level"] for c in calls} == {"ad","account","campaign","adset"}
    assert any(c.get("breakdowns")=="publisher_platform,platform_position" for c in calls)
    assert "control" in result and "maximum_daily" in result
