from datetime import date, datetime, timezone
import httpx
import pytest
from backend import audience_response as ar, facebook_analytics as fa, organic_observations as obs

DAY = date(2026,12,25)
T = "2026-12-25T14:00:00+00:00"
U = "2026-12-25T15:00:00+00:00"


def reading(a,b,v,fb=True):
    platform = "Facebook" if fb else "Instagram"
    row = {"Platform":platform,"Publication date (UTC)":"2026-12-20T00:00:00Z"}
    keys = ar.fields(fb)[:3]
    obs.measure(row,[(T,dict(zip(keys,(a,b,v))))],DAY,DAY,True)
    return row


def test_weighted_and_zero():
    rows = [reading(16,1,160),reading(0,0,300),reading(1,0,0)]
    result = ar.summary(rows,"Facebook")
    assert rows[1][ar.FB_RATE]==0 and rows[2][ar.FB_RATE] is None
    assert result["Rate coverage"]=="2/3" and result[ar.FB_RATE]==pytest.approx(100*17/460)


def test_ig_surface_isolation():
    r = reading(3,1,691,False)
    assert r[ar.IG_COUNT]==4 and r[ar.IG_RATE]==pytest.approx(400/691)
    assert r["Instagram-only paid views"] is None and r["Instagram-only combined rate (%)"] is None


def test_unmatched_and_declining():
    row={"Platform":"Facebook"}
    a,b,v = ar.fields(True)[:3]
    obs.measure(row,[(T,{a:1,b:2}),(U,{v:5})],DAY,DAY,True)
    assert row[ar.FB_COUNT]==3 and row[ar.FB_RATE] is None
    obs.measure(row,[(T,{a:1}),(U,{v:5,b:0})],DAY,DAY,True)
    assert row[ar.FB_COUNT] is None
    obs.measure(row,[(T,{a:3,b:0,v:1}),(U,{a:2,b:1,v:3})],DAY,DAY)
    assert row[ar.FB_COUNT] is None


def test_exact_windows_and_no_summing():
    def reply(req):
        period=req.url.params["period"]
        return httpx.Response(200,json={"data":[{"name":"page_total_media_view_unique","period":period,
            "values":[{"value":0 if period=="week" else 50,"end_time":"2026-12-26T08:00:00+0000"}]}]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        rows=fa.collect_page_metrics(client,"p","fixture","v26.0",DAY,DAY,DAY,rolling_only=True)
    data={"page":[dict(metric=m,day=d,basis=b,value=v,period_end_at=t,collected_at=U,availability=s,
                       page_id="p",api_version="v26.0") for m,d,b,v,t,offset,s in rows if b=="point"]}
    assert len(data["page"])==2
    check=lambda start:[x["Page Viewers (combined)"] for x in ar.page_periods(data,start,DAY) if x["Exact selection"]]
    assert check(date(2026,12,19))==[0] and check(date(2026,12,18))==[]


def test_lifetime_csv_fallback():
    r={"Platform":"Facebook","Platform ID":"1"}
    d={**r,"CSV Reactions (unsplit)":1,"CSV Comments (unsplit)":0,"CSV Reactions (unsplit) UTC":T,
       "CSV Comments (unsplit) UTC":T,"CSV unsplit views":4,"CSV views as of":T}
    report={"rows":[r],"suite":{"Distribution":[d]}}
    ar.apply(report,[],True)
    assert r[ar.FB_RATE]==25 and d[ar.FB_COUNT]==1


def test_matched_subspan_keeps_independent_totals_and_requires_real_baselines():
    a,b,v=ar.fields(True)[:3]
    def measure(samples):
        row={"Platform":"Facebook","Publication date (UTC)":"2026-12-01T00:00:00Z"}
        obs.measure(row,samples,DAY,DAY)
        return row
    samples=[("2026-12-25T11:00:00Z",{a:0,v:1}),
             ("2026-12-25T12:00:00Z",{b:0}),
             (T,{a:3,b:1,v:10})]
    row=measure(samples)
    assert row[ar.FB_COUNT] is row[ar.FB_RATE] is None
    row=measure(samples+[(U,{a:4,b:1,v:15})])
    assert row[a]==4 and row[b]==1 and row[v]==14
    assert row[ar.FB_COUNT]==1 and row[ar.FB_RATE]==20
    assert row["Response from UTC"]==T
    zero=measure(samples+[(U,{a:3,b:1,v:10})])
    assert zero[ar.FB_RATE] is None and zero["Response coverage note"]=="Zero matched views"
    assert measure(samples+[(U,{a:2,b:1,v:15})])[ar.FB_COUNT] is None
    assert measure(samples+[("2026-12-26T05:00:00Z",{a:4,b:1,v:15})])[ar.FB_COUNT] is None


def test_rate_weights_use_triple_not_longer_pair():
    a,b,v=ar.fields(True)[:3]
    row={"Platform":"Facebook"}
    obs.measure(row,[("2026-12-25T11:00:00Z",{a:0,b:0}),(T,{a:3,b:1,v:10}),(U,{a:3,b:1,v:15})],DAY,DAY)
    assert row[ar.FB_COUNT]==4 and row[ar.FB_RATE]==0
    assert ar.summary([row],"Facebook")["Matched interactions"]==0
