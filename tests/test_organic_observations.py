from datetime import date, datetime, timedelta, timezone
import json
import pytest

from backend import organic_observations as obs, reporting
from frontend.organic_report import build_sheets
from frontend.reporting import package

START, END = date(2026,12,1), date(2026,12,18)
PUB = datetime(2026,12,1,15,tzinfo=timezone.utc)


def sample(hours, **values):
    return ((PUB+timedelta(hours=hours)).isoformat(),values)


def post(platform="Instagram", published=PUB):
    return {"Platform":platform,"Publication date (UTC)":published.isoformat()}


def test_in_range_publication_and_independent_cutoff():
    row=post()
    evidence=obs.measure(row,[sample(24,**{obs.MEDIA:12,"Total engagements":0}),
                              sample(48,Saves=0),sample(540,**{obs.MEDIA:999})],START,END)
    assert row[obs.MEDIA]==12 and row["Engagement rate"]==0 and row["Views per day"]==12
    assert row["Saves"]==0 and row["Shares"] is None and sum("Value" in entry for entry in evidence)==3
    assert row["Organic link CTR"] is None and row["Product enquiry rate"] is None


def test_no_lifetime_fallback_for_older_publications():
    row=post("Facebook",PUB-timedelta(days=30))
    history=[sample(-24,**{"Combined views":2}),sample(1,**{"Combined views":20,"Combined reactions":9}),
             sample(25,**{"Combined views":24,"Combined reactions":8,"Combined link clicks":7,
                          "Combined unique viewers":10})]
    obs.measure(row,history,START,END)
    assert row["Combined views"]==4 and row["Combined Views per day"]==4
    assert row["Combined unique viewers"] is None and row["Combined link clicks"] is None
    assert row["Combined reactions"] is None and row[obs.MEDIA] is None


def test_independent_samples_and_stale_metric_do_not_create_rate():
    history=[dict(observed_at=sample(h)[0],api_version="v26.0",metrics=dict(source="Instagram Graph API",**data))
             for h,data in [(24,dict(views=5,total_interactions=1)),(48,dict(views=8)),(72,dict(test=True,views=100))]]
    row=post()
    obs.measure(row,obs.observations("instagram",history,END),START,END,True)
    assert row[obs.MEDIA]==8 and row["Total engagements"]==1 and row["Engagement rate"] is None


def test_windows_do_not_invent_readings():
    windows=list(obs.windows(post(),[sample(24,views=10),sample(85,views=14)],END))
    assert len(windows)==9
    windows=[windows[i] for i in (2,4,5,7,8)]
    assert windows[0]["Status"]=="Exact"
    assert windows[1]["Status"].startswith("Incomplete") and windows[1]["Actual hours"]==24
    assert windows[2]["Actual hours"]==85 and "open" in windows[3]["Status"]
    assert windows[4]["Observed views"]==14
    assert list(obs.windows(post(),[sample(25,views=55)],END))[2]["Status"]=="Unavailable"


def fixture(platform="Meta",**kw):
    caption="Citizen Promaster Dive. Message us to learn more about this watch."
    items=[dict(id=n,source=n,external_id=n+"1",title=caption,published_at=PUB.isoformat())
           for n in ("facebook","instagram","shopify")]
    details={i["id"]:dict(metadata={},observations=[sample(24,**{k:6})])
             for i,k in zip(items,["Combined views",obs.MEDIA])}
    return reporting.project(reporting.Organic(platform=platform,start=START,end=END,**kw),
                             dict(items=items,sources=[]),details,{"page":[]},{},{})


@pytest.mark.parametrize("platform",["All Organic","Meta","Facebook","Instagram","Reddit","Shopify Blog"])
@pytest.mark.parametrize("snapshots",[False,True])
def test_shared_reports(platform,snapshots):
    report=fixture(platform,snapshots=snapshots)
    book=build_sheets(report,[])
    assert all(k in book for k in ("Selected period","Lifetime through end","Previous content","Observation windows"))
    assert package(book,True) and package(book,False)
    if platform=="Meta":
        assert len(report["rows"])==2 and len(report["checkpoints"])==18
        assert len([r for r in book["Performance summary"] if r["Platform"]=="Total reported" and r["Metric"]=="Content published" and r["Current"]==2])==1
        assert all(r["Creative match"]=="Unverified" and r["Matching copy on other platform"] for r in report["rows"])
        payload,_=reporting.evidence(report,"Citizen models","Customer acquisition")
        assert "Promaster Dive" in json.dumps(payload) and "Message us" not in json.dumps(payload)


def test_meta_is_partition_and_keeps_product_filters():
    report=fixture()
    assert report["period"]==fixture(snapshots=True)["period"]
    assert report["lifetime_rows"]==fixture(snapshots=True)["lifetime_rows"]
    assert len(fixture(ids=["instagram"])["rows"])==1
    assert not fixture(kinds=["not available"])["rows"]
    assert not fixture(lifetime=True)["old"]
    assert obs.features("Citizen BY1010-57H")["Citizen reference"]=="BY1010-57H"



def test_checkpoint_due_once_per_age_window():
    from backend.organic_checkpoints import due
    for h in obs.WINDOWS:
        now=PUB+timedelta(hours=h,minutes=-15)
        assert due(PUB,now)
        assert not due(PUB,now,now-timedelta(minutes=1))
        assert not due(PUB,PUB+timedelta(hours=h,minutes=1))


def test_counter_recovery_reports_net_without_counting_rebound():
    row=post("Facebook",PUB-timedelta(days=3))
    points=[sample(h,**{"Combined views":n}) for h,n in [(1,30),(2,0),(3,31)]]
    audit=obs.measure(row,points,START,END)
    assert row["Combined views"]==1
    assert any("intermediate decline" in r["Coverage"] for r in audit)


def test_matching_dates_required_for_rates():
    row=post()
    row["Organic impressions"]=40
    row["Link clicks"]=5
    row["Verified organic enquiries"]=1
    obs.measure(row,[sample(48,**{obs.MEDIA:10})],START,END)
    assert row["Product enquiry rate"] is None and row["Organic link CTR"] is None
    row["Organic impressions daily coverage"]="18/18"
    obs.measure(row,[],START,END)
    assert row["Organic link CTR"]==0.125


def test_no_cross_platform_aggregation_of_reach_or_combined_views():
    from frontend.organic_report import combined
    records=combined([{"Platform":p,obs.REACH:7,"Combined views":12,"Tagged sessions":0} for p in ("Facebook","Instagram")])
    assert all(r["Metric"] not in (obs.REACH,"Combined views") for r in records)
    assert next(r for r in records if r["Metric"]=="Tagged sessions")["Current"]==0


def test_live_layout_filters_and_one_download(monkeypatch):
    from frontend import organic_report,instagram_report,reporting as exports
    from streamlit.testing.v1 import AppTest
    def api(url,*args,**kw):
        if url.endswith("/content"):
            return {"items":[]}
        data=kw["payload"]
        return fixture(data["platform"],snapshots=data["snapshots"],lifetime=data["lifetime"])
    monkeypatch.setattr(organic_report,"call",api)
    monkeypatch.setattr(instagram_report,"account",lambda *a,**kw:{})
    books=[]
    original=exports.package
    def record(sheets,zipped):
        books.append((sheets,zipped))
        return original(sheets,zipped)
    monkeypatch.setattr(exports,"package",record)
    app=AppTest.from_string("from frontend.organic_report import show\nshow('test','local',False)",default_timeout=30).run()
    def change(label,option):
        next(r for r in app.radio if r.label==label).set_value(option).run()
        assert not app.exception and len(app.get("download_button"))==1
    assert not app.exception
    change("Organic platform","Meta")
    change("Content performance basis","Lifetime Performance")
    change("Report format","CSV ZIP")
    assert books[-1][1] and len(books[-1][0]["Selected period"])==2
    change("Organic platform","Facebook")
    change("Organic platform","Instagram")
    change("Content performance basis","Selected Period Performance")
    change("Report format","Excel")
    assert not books[-1][1] and len(books[-1][0]["Lifetime through end"])==1


def test_hourly_schedule_preserves_one_daily_sync(monkeypatch):
    from backend import organic_checkpoints as job, content_jobs
    calls=[]
    monkeypatch.setattr(job,"checkpoints",lambda: calls.append("checkpoint"))
    monkeypatch.setattr(content_jobs,"main",lambda args: calls.append(("daily",args)))
    for hour in range(24):
        job.scheduled(PUB.replace(hour=hour))
    assert len(calls)==24 and calls[20]==("daily",[]) and calls.count("checkpoint")==23
