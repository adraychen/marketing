from datetime import date
from types import SimpleNamespace
import json
import pytest
from backend import meta_reach as reach, meta_performance as perf, meta_accounts as policy
from frontend.meta_performance import export_rows


def test_exact_query():
    def rows(path,params):
        assert path=="act_"+policy.SECONDARY+"/insights"
        assert params["level"]=="account" and "time_increment" not in params
        assert set(json.loads(params["filtering"])[0]["value"])==set(policy.APPROVED)
        assert params["breakdowns"]=="publisher_platform"
        yield dict(account_id=policy.SECONDARY,date_start="2026-12-14",date_stop="2026-12-23",
                   reach="7",impressions="9",publisher_platform="facebook")
    args=(SimpleNamespace(rows=rows),policy.SECONDARY,"2026-12-14","2026-12-23",list(policy.APPROVED),True)
    assert reach.fetch(*args)["facebook"]["reach"]=="7"
    with pytest.raises(ValueError):
        reach.fetch(*args[:3],"2026-12-22",*args[4:])
    with pytest.raises(ValueError):
        reach.fetch(*args[:4],[],True)


@pytest.mark.parametrize("account",["",policy.PRIMARY])
def test_exact_reach(monkeypatch, account):
    s,e=date(2026,12,14),date(2026,12,23)
    a=dict(account_id=account or "all",synced_from=s,synced_through=e,synced_at=e,data={"currency":"CAD"},spend_verified=True)
    rows=[dict(account_id=policy.PRIMARY,day=str(s),ad_id="1",campaign_id="2",adset_id="3",
               impressions=10,reach=8,frequency=99,clicks=2,inline_link_clicks=3,spend=1)]
    data=dict(account=a,accounts=[dict(a,account_id=i) for i in policy.selected(account)],
              daily=rows,platform_daily=[],campaigns=[],ads=[],adsets=[])
    f=perf.Filters(account_id=account,start=s,end=e)
    r=perf.build(data,({}, {}, []),f,s)
    v=r["levels"]["Total"][0]["current"]["values"]
    assert v["reach"] is None and v["frequency"] is None
    assert (v["ctr"],v["link_ctr"],v["cpc"],v["link_cpc"],v["cpm"])==(.2,.3,.5,1/3,100)
    monkeypatch.setattr(reach,"lookup",lambda *args:{"":dict(reach=7,impressions=11)})
    reach.attach(r,"org",f)
    assert v["reach"] is None
    monkeypatch.setattr(reach,"lookup",lambda *args:{"":dict(reach=7,impressions=10)})
    reach.attach(r,"org",f)
    assert v["reach"]==(7 if account else None)
    assert v["frequency"]==(10/7 if account else None)
    assert next(i for i in export_rows(r,"Accounts") if i["account_id"]==policy.PRIMARY)["reach"]==7
    empty=r["levels"]["Daily"][-1]["current"]["values"]
    assert empty["impressions"]==empty["clicks"]==empty["inline_link_clicks"]==0
    assert empty["cpm"] is empty["ctr"] is empty["link_ctr"] is empty["cpc"] is empty["link_cpc"] is None
