"""Synthetic mixed-distribution rows. Real IDs and values are checked separately."""
from datetime import datetime,timezone,date
from types import SimpleNamespace
import pytest
from backend import suite,reel_report,organic_observations as obs

NOW=datetime(2026,12,24,tzinfo=timezone.utc)
CSV='\ufeffPage ID,Post ID,Publish time,Date,Views,Views from Organic posts,Views from Boosted posts,Average Seconds viewed,Duration (sec),Percentage of total views at interval 1,Description\n123,123456789012345678,12/19/2026 16:01,Lifetime,21,16,5,5.279,21,0.67,"=unsafe\ncaption"'

def parse(s):
    return suite.parse(s,"America/Los_Angeles",NOW)[3][0]

def test_synthetic_mixed():
    record=parse(CSV)
    assert record["post"]=="123456789012345678" and record["published"].endswith("-08:00")
    assert "Description" not in record["values"]
    record["item"]="a"
    batch=dict(batch="b",account="123",platform="facebook",records=[record],observed=NOW,zone="UTC",imported=NOW,reversed=None,preset="Detailed")
    post={"Platform":"Facebook","Platform ID":"123_"+record["post"],"Content ID":"a","Content":"Test","Content type":"Reel"}
    report={"lifetime_rows":[post],"linked":[]}
    details={"a":{"observations":[(NOW.isoformat(),{"Combined views":20})]}}
    f=SimpleNamespace(platform="Meta",latest=False,end=NOW.date())
    result=reel_report.build(report,details,[batch],{},f)
    r,=result["Reel performance"]
    assert r["CSV organic views"]==16 and r["CSV boosted views"]==5 and r["API organic views"] is None
    assert r["CSV watched % (derived)"]==pytest.approx(527.9/21)
    assert result["Retention intervals"][0]["Interval index"]==1
    assert result["Source reconciliation"][0]["Status"]=="Conflict"
    batch["reversed"]=NOW
    assert not reel_report.build(report,details,[batch],{},f)["Business Suite lifetime"]

@pytest.mark.parametrize("invalid",["-2","nan","inf","1.5","=1"])
def test_invalid(invalid):
    with pytest.raises(ValueError):
        parse(CSV.replace(",16,",","+invalid+","))

def test_zero_and_missing():
    v=parse(CSV.replace(",16,5,",",0,,"))["values"]
    assert v["Views from Organic posts"]==0 and "Views from Boosted posts" not in v

def test_ig_native_seconds():
    raw={"period":"lifetime","source":"Instagram Graph API","ig_reels_avg_watch_time":8223,
         "availability":{"ig_reels_avg_watch_time":"Reported"}}
    data=obs.observations("instagram",[dict(api_version="v26.0",observed_at=NOW,metrics=raw)],date.max)
    assert data[0][1]["API average (ms)"]/1000==8.223
    assert "API average (ms)" in obs.NON_ADDITIVE


def test_follower_breakdown_never_implies_organic():
    import httpx
    from backend.connectors.content import facebook_metrics
    def reply(req):
        if req.url.params.get("breakdown")=="is_from_followers":
            return httpx.Response(200,json={"data":[{"name":"post_media_view","total_value":{"breakdowns":[
                {"dimension_keys":["is_from_followers"],"results":[{"dimension_values":["false"],"value":677}]}]}}]})
        return httpx.Response(200,json={"data":[]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as c:
        data=facebook_metrics(c,"1_2","fake","v26.0",content_type="reel")
        assert data["non_follower_views"]==677
        assert "post_media_view_organic" not in data and "post_media_view_paid" not in data


def test_instagram_separate_surface_counters():
    import httpx
    from backend.connectors.instagram import insights
    def reply(req):
        name=req.url.params["metric"]
        if name in ("views","total_views"):
            return httpx.Response(200,json={"data":[{"name":name,"values":[{"value":13 if name=="views" else 691}]}]})
        return httpx.Response(400,json={"error":{"code":100,"message":"Unsupported metric"}})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        raw=insights(client,"123","fake","v26.0","photo")
    data=obs.observations("instagram",[dict(api_version="v26.0",observed_at=NOW,metrics=raw)],date.max)
    assert data[0][1]["Organic media views"]==13
    assert data[0][1]["IG total views (all surfaces)"]==691
    assert "Paid views" not in data[0][1]

def test_ai_surface_coverage_is_rendered_separately():
    from backend.reporting import evidence
    rows=[{"Content":"Public title","Platform":"Instagram","Creative":"Reel","Collection":"Example",
           "CTA / themes":None,"API organic views":13,"IG total views (all surfaces)":691,
           "CSV unsplit views":691,"IG native skip rate":0}]
    data,_=evidence({"scope":{},"suite":{"Reel performance":rows}},"Reels","Awareness")
    assert data["items"][0]["values"]=={"API organic views":13,"IG native skip rate":0}
    assert "|Instagram|13|N/A|691|" in reel_report.evidence_table(rows)
