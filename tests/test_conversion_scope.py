from datetime import date
import pytest
from backend import meta_performance as mp, meta_reach


def sample(**values):
    return dict(day="2026-11-14", objective="Sales", kind="Conventional ads",
                attribution_setting="7d_click", impressions=10, spend=10, **values)


def test_sparse_requires_matching_period_evidence():
    current = mp.aggregate([sample(website_purchases=1,website_purchase_value=314.5),sample()], True)
    record = dict(current=current,previous=mp.aggregate([],False))
    action = dict(action_type="offsite_conversion.fb_pixel_purchase",value="1")
    row = dict(impressions="20",spend="21",actions=[action,dict(action_type="purchase",value="1")],
               action_values=[dict(action,value="314.5")])
    v = current["values"]
    meta_reach.verify_purchases(record,row)
    assert v["meta_cpa"] is v["meta_roas"] is None
    meta_reach.verify_purchases(record,dict(row,spend="20"))
    assert v["meta_cpa"] == 20 and v["meta_roas"] == pytest.approx(314.5/20)
    assert v["website_purchases"] == 1


def test_confirmed_zero_and_missing():
    v = mp.aggregate([sample(website_purchases=0,website_purchase_value=0)],True)["values"]
    assert v["meta_cpa"] is None and v["meta_roas"] == 0
    assert mp.aggregate([sample()],True)["values"]["meta_roas"] is None
    assert mp.aggregate([dict(sample(website_purchase_value=0),spend=0)],True)["values"]["meta_roas"] is None


def test_shopify_empty_requires_coverage_and_no_unresolved_orders():
    d = date(2026,12,16)
    coverage = {"shopify_orders":dict(start_day=d,end_day=d)}
    data = dict(account=dict(synced_from=d,synced_through=d),daily=[dict(sample(),day=str(d))],platform_daily=[])
    def values(c,events):
        groups,_,_ = mp.period(data,(events,c),mp.Filters(start=d,end=d),d,d)
        return groups["Total"]["Total"]["values"]
    v = values(coverage,[])
    assert v["orders"] == v["sales"] == v["shop_roas"] == 0 and v["shop_cpa"] is None
    assert values({},[])["orders"] is None
    assert values(coverage,[dict(day=str(d),unresolved_order=True)])["orders"] is None
    v = values(coverage,[dict(day=str(d),orders=1,sales=314.5),dict(day=str(d),orders=1,sales=None)])
    assert v["shop_roas"] is None and v["orders"] == 2


def test_utm_conflicts_and_reuse():
    ads = {i:dict(id=i,adset_id="set"+i,creative=dict(url_tags="utm_campaign=sale&utm_content=original")) for i in "ab"}
    index = mp.tag_index(ads.values())
    def resolve(content,term):
        return mp.identify(dict(campaign="sale",content=content,term=term),ads,index)
    assert "ad_id" not in resolve("original",None)
    assert resolve("original","seta")["ad_id"] == "a"
    assert not resolve("other","seta")
