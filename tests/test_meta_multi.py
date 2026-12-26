"""December 16–18 Ads Manager reference, plus synthetic collision and outage cases."""
import csv
from datetime import date, datetime, timezone
from io import BytesIO, StringIO
import json
import os
from uuid import uuid4
from zipfile import ZipFile

import pytest
from backend import meta_ads, meta_accounts as policy, meta_performance as perf, meta_analysis, overview_paid
from backend.meta_accounts import PRIMARY, SECONDARY
from frontend.meta_performance import export_rows
from frontend.reporting import package

FIRST, END = date(2026,12,16), date(2026,12,18)
BOOST, SITE = policy.APPROVED


def metric(ad, spend, impressions, clicks, links, platform=None, day=18, landing=None, messages=None):
    campaign, adset = policy.APPROVED.get(ad, ("primary-c", "primary-s"))
    row = dict(ad_id=ad, campaign_id=campaign, adset_id=adset, day=f"2026-12-{day}",
               account_id=SECONDARY if ad in policy.APPROVED else PRIMARY,
               spend=spend, impressions=impressions, clicks=clicks, inline_link_clicks=links,
               actions=[dict(action_type=perf.ACTIONS[k], value=str(v)) for k,v in
                        (("landing", landing), ("messaging", messages)) if v is not None])
    if platform:
        row["publisher_platform"] = platform
    return row


def sample():
    # Graph API daily rows and independent publisher breakdown, read 2026-12-19.
    daily = [metric(SITE,.59,107,9,10,day=16,landing=10),
             metric(SITE,2.25,435,26,23,day=17,landing=24),
             metric(BOOST,2.70,275,8,7,day=17,messages=1),
             metric(SITE,2.86,492,32,29,landing=26),
             metric(BOOST,3.03,172,6,6,messages=2)]
    parts = [metric(SITE,.57,103,9,10,"facebook",16,10),
             metric(SITE,.02,4,0,0,"instagram",16),
             metric(SITE,2.05,381,26,23,"facebook",17,24),
             metric(SITE,.20,54,0,0,"instagram",17),
             dict(daily[2],publisher_platform="instagram"),
             metric(SITE,2.49,428,30,27,"facebook",18,24),
             metric(SITE,.37,64,2,2,"instagram",18,2),
             dict(daily[4],publisher_platform="instagram")]
    return daily, parts


def resources():
    creatives = {BOOST: dict(source_instagram_media_id="18153897481566287"),
                 SITE: dict(object_story_spec={"link_data":{"link":"https://okoostore.com"}})}
    return dict(ads=[dict(id=a,campaign_id=c,adset_id=s,account_id=SECONDARY,
                          creative=dict(creatives[a],url_tags="utm_campaign=shared")) for a,(c,s) in policy.APPROVED.items()],
                campaigns=[dict(id=c,account_id=SECONDARY) for c,s in policy.APPROVED.values()],
                adsets=[dict(id=s,campaign_id=c,account_id=SECONDARY) for c,s in policy.APPROVED.values()])


def build(**kw):
    daily, parts = sample()
    first = metric("primary",10,100,8,4)
    account = dict(account_id="all",synced_from=FIRST,synced_through=END,synced_at=END,data=dict(currency="CAD"))
    data = dict(account=account, daily=daily+[first], platform_daily=parts+[dict(first,publisher_platform="facebook")],
                platform_status=dict(start=str(FIRST),end=str(END)), **resources())
    data["ads"].append(dict(id="primary",campaign_id="primary-c",account_id=PRIMARY,creative=dict(url_tags="utm_campaign=shared")))
    events = [dict(day=str(END),orders=1,sales=314.50,tags=dict(campaign="shared"))]
    return perf.build(data,(set(),{},events),perf.Filters(start=FIRST,end=END,**kw),FIRST)


@pytest.mark.parametrize("platform,expected", [("",(11.43,1481,81,75,60,3)),("facebook",(5.11,912,65,60,58,None)),
                                               ("instagram",(6.32,569,16,15,2,3))])
def test_delivery_and_files(platform,expected):
    report = build(account_id=SECONDARY,platform=platform)
    assert not report["issues"]
    assert sum(r["spend"] for r in report["daily"]) == pytest.approx(expected[0])
    values = report["levels"]["Total"][0]["current"]["values"]
    for key, value in zip(("spend","impressions","clicks","inline_link_clicks","landing","messaging"),expected):
        assert values[key] == (pytest.approx(value) if value is not None else None)
    assert values["orders"] is None and values["website_purchases"] is None
    rows = list(export_rows(report,"Ads and creative"))
    assert all(r["account_id"]==SECONDARY for r in rows[:-1])
    assert rows[-1]["spend"] == pytest.approx(expected[0])
    with ZipFile(BytesIO(package({"Ads":rows}, True))) as z:
        data = list(csv.DictReader(StringIO(z.read("Ads.csv").decode("utf-8-sig"))))
        assert float(data[-1]["spend"]) == pytest.approx(expected[0])
    with ZipFile(BytesIO(package({"Ads":rows}))) as z:
        assert SECONDARY.encode() in z.read("xl/sharedStrings.xml")
        assert str(expected[0]).encode() in z.read("xl/worksheets/sheet1.xml")


def test_combined_scope_ambiguous_order_and_ai():
    report = build()
    levels = report["levels"]
    total = levels["Total"][0]["current"]["values"]
    assert total["orders"] == 1 and total["sales"] == 314.50
    assert total["spend"] == pytest.approx(21.43)
    assert sum(x["current"]["values"]["spend"] for x in levels["Accounts"]) == pytest.approx(21.43)
    assert all(x["current"]["values"]["orders"] is None for x in levels["Accounts"])
    assert build(account_id=PRIMARY)["levels"]["Total"][0]["current"]["values"]["spend"] == 10
    assert next(r for r in levels["Ads and creative"] if r["id"]==BOOST)["content_id"]=="18153897481566287"
    assert build(kind="Boosted posts")["levels"]["Total"][0]["current"]["values"]["spend"] == 5.73
    assert build(kind="Conventional ads",account_id=SECONDARY)["levels"]["Total"][0]["current"]["values"]["spend"] == 5.70
    evidence, labels = meta_analysis.evidence(report,"Accounts","Overall performance")
    assert len(labels)==2 and SECONDARY not in json.dumps(evidence)
    assert evidence["total"]["current"]["values"]["messaging"] == 3


def test_closed_secondary_inventory():
    data = resources()
    data["ads"].extend([dict(id="other",creative=dict(link_url="https://okoostore.com.example.org")),
                        dict(id="candidate",creative=dict(link_url="https://okoostore.com/products/watch"))])
    data["campaigns"].append(dict(id="personal"))
    rows = sample()[0]+[metric("other",999,1,1,1)]
    clean, metrics, pending = policy.restrict(SECONDARY,data,rows)
    assert len(metrics)==5 and len(clean["ads"])==len(clean["campaigns"])==2
    assert pending=={"other":["Unverified"],"candidate":["Okoo destination"]}
    assert not policy.allowed(SECONDARY,dict(metrics[0],campaign_id="wrong"))
    with pytest.raises(ValueError):
        policy.selected("708474926577488")


@pytest.mark.parametrize("failed",policy.ACCOUNTS)
def test_independent_scheduler(monkeypatch,failed):
    calls=[]
    monkeypatch.setattr(meta_ads,"configuration",lambda org:dict(account_id=PRIMARY,token="same"))
    def sync(org,config,days):
        calls.append(config["account_id"])
        assert config["token"]=="same"
        if config["account_id"]==failed:
            raise meta_ads.MetaAdsError("denied")
        return dict(daily_ad_rows=1)
    monkeypatch.setattr(meta_ads,"sync_account",sync)
    result=meta_ads.run_sync("org")
    assert calls==[PRIMARY,SECONDARY] and result["partial"]
    assert result["accounts"][failed]["status"]=="failed"
    assert any(r["status"]=="succeeded" for r in result["accounts"].values())


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"),reason="requires migrated local PostgreSQL")
def test_repeat_sync_and_overview(monkeypatch):
    org=str(uuid4())
    monkeypatch.setenv("DATABASE_URL",os.environ["TEST_DATABASE_URL"])
    monkeypatch.setattr(meta_ads,"configuration",lambda org:dict(account_id=PRIMARY,token="fixture",version="v25.0",token_expires_at=None))
    class Clock(datetime):
        @classmethod
        def now(cls,tz=timezone.utc):
            return cls(2026,12,19,14,tzinfo=tz)
    monkeypatch.setattr(meta_ads,"datetime",Clock)
    monkeypatch.setattr(meta_ads.Reader,"get",lambda self,*a:dict(account_id=self.config["account_id"],timezone_name="Canada/Eastern"))
    daily,parts=sample()
    other=metric("unrelated",999,20,20,20)
    def fetch(client,cfg,start,end):
        assert end==END
        aid=cfg["account_id"]
        return (dict(currency="CAD",timezone_name="Canada/Eastern"),resources() if aid==SECONDARY else {},
                daily+[other] if aid==SECONDARY else [metric("primary",10,100,8,4)])
    monkeypatch.setattr(meta_ads,"fetch",fetch)
    monkeypatch.setattr(meta_ads,"fetch_platforms",lambda client,cfg,*args: parts+[dict(other,publisher_platform="facebook")]
                        if cfg["account_id"]==SECONDARY else [metric("primary",10,100,8,4,"facebook")])
    with meta_ads.database() as cur:
        cur.execute("insert into marketing_organizations(id,name) values(%s,'Local test')",(org,))
    try:
        for _ in range(2):
            assert not meta_ads.run_sync(org)["partial"]
        for account,spend in [("",21.43),(PRIMARY,10),(SECONDARY,11.43)]:
            data=meta_ads.report(org,FIRST,END,account)
            assert not data["platform_reconciliation"] and data["coverage"]
            assert sum(r["spend"] for r in data["daily"])==pytest.approx(spend)
            result=perf.report(org,perf.Filters(account_id=account,start=FIRST,end=END))
            assert result["levels"]["Total"][0]["current"]["values"]["spend"]==pytest.approx(spend)
            with meta_ads.database() as cur:
                accounts=list(overview_paid.accounts(cur,org,FIRST,END,account))
                assert overview_paid.performance(accounts,[FIRST,END])["spend"]==pytest.approx(spend)
        def empty_spend(account=""):
            day = date(2026,12,15)
            report = perf.report(org,perf.Filters(account_id=account,start=day,end=day))
            return report["levels"]["Total"][0]["current"]["values"]["spend"]
        assert empty_spend() == 0
        # A later rejected secondary request leaves the last successful rows intact.
        def outage(client,cfg,start,end):
            if cfg["account_id"]==SECONDARY:
                raise meta_ads.MetaAdsError("unavailable")
            return fetch(client,cfg,start,end)
        monkeypatch.setattr(meta_ads,"fetch",outage)
        response=meta_ads.run_sync(org)
        assert response["partial"] and response["accounts"][PRIMARY]["status"]=="succeeded"
        assert meta_ads.status(org)["runs"][0]["status"]=="failed"
        assert empty_spend() is None and empty_spend(PRIMARY) == 0
        retained=meta_ads.report(org,FIRST,END,SECONDARY)
        assert sum(r["spend"] for r in retained["daily"])==pytest.approx(11.43)
        assert len(retained["platform_daily"])==8
        with meta_ads.database() as cur:
            for table in ("marketing_meta_ads_daily","marketing_meta_platform_daily"):
                cur.execute(f"select count(*) from {table} where organization_id=%s and ad_id='unrelated'",(org,))
                assert not cur.fetchone()["count"]
    finally:
        with meta_ads.database() as cur:
            for table in ("platform_daily","ads_daily","ads_resources","ads_sync_runs","ads_accounts"):
                cur.execute(f"delete from marketing_meta_{table} where organization_id=%s",(org,))
            cur.execute("delete from marketing_organizations where id=%s",(org,))


def test_account_picker_and_exports(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from frontend import meta_performance as page
    captured = []
    def fake_call(url, *args, **kwargs):
        if url.endswith("/status"):
            return {"accounts":[dict(account_id=a, data={}, synced_from=str(FIRST), synced_through=str(END),
                                     synced_at=str(END)) for a in policy.ACCOUNTS]}
        payload=kwargs["payload"]
        return build(**{k:v for k,v in payload.items() if k not in ("start","end")})
    original=page.reporting.package
    def capture(book,zipped):
        content=original(book,zipped)
        captured.append((zipped,book["Performance summary"][0]["spend"],len(ZipFile(BytesIO(content)).namelist())))
        return content
    monkeypatch.setattr(page,"call",fake_call)
    monkeypatch.setattr(page.reporting,"package",capture)
    app=AppTest.from_string("from frontend.meta_performance import show\nshow('local','live')",default_timeout=25).run()
    assert not app.exception and captured[-1][1]==pytest.approx(21.43)
    picker=next(w for w in app.selectbox if w.label=="Meta advertising account")
    assert picker.options==list(policy.LABELS.values())
    picker.select(SECONDARY).run()
    assert not app.exception and captured[-1][1]==pytest.approx(11.43)
    next(w for w in app.radio if w.label=="Report format").set_value("CSV ZIP").run()
    assert not app.exception and captured[-1][0] and captured[-1][1]==pytest.approx(11.43)
    assert len(app.get("download_button"))==1
