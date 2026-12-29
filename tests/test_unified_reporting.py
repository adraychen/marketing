import csv
import json
from datetime import date, timedelta
from io import BytesIO, StringIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest

from backend import meta_performance as paid, meta_analysis, reporting
from backend.organic_links import paid_link
from frontend.reporting import package
from frontend.meta_performance import export_rows


END = date(2026,12,15)


def delivery(**filters):
    day=str(END)
    ads=[{"id":str(n),"campaign_id":"c","adset_id":"s"+str(n),"name":"Private campaign",
          "creative":{"object_story_spec":{"video_data":{"message":"Private caption"}}}} for n in (1,2)]
    ads[0].update(is_boosted_post=True,boosted_post_id="post")
    rows=[dict(day=day,ad_id=a["id"],campaign_id="c",adset_id=a["adset_id"],spend=10,
               impressions=100,reach=70,clicks=5,inline_link_clicks=0) for a in ads]
    data=dict(account=dict(account_id="acct",synced_at=day,synced_from="2026-01-01",synced_through=day,
                           data=dict(currency="CAD")),campaigns=[dict(id="c")],adsets=[dict(id="s1"),dict(id="s2")],
              ads=ads,daily=rows,platform_daily=[dict(r,publisher_platform="facebook") for r in rows],
              platform_status=dict(start="2026-01-01",end=day))
    events=[dict(day=day,tags={"campaign":"c","content":"1"},publisher_platform="facebook",enquiries=1)]
    args=dict(start=END,end=END)
    args.update(filters)
    return paid.build(data,([],{},events),paid.Filters(**args),END)


@pytest.mark.parametrize("filters", [{"ads":["1"]},{"adsets":["s1"]},{"kind":"Boosted posts"},{"platform":"facebook","ads":["1"]}])
def test_paid_filter_and_enquiry_do_not_create_sales(filters):
    result=delivery(**filters)
    row=list(export_rows(result,"Ads and creative"))[-1]
    assert row["spend"]==10 and row["enquiries"]==1
    assert row["sales"] is None and row["website_purchases"] is None
    assert row["inline_link_clicks"]==0 and row["link_cpc"] is None
    assert result["levels"]["Creative formats"][0]["id"]=="Video"


def test_lifetime_no_previous_or_duplicated_reach_and_paid_ai(monkeypatch):
    result=delivery(start=None)
    total=list(export_rows(result,"Platforms"))[-1]
    assert total["spend"]==20 and total["reach"] is None
    assert total["spend_previous"] is None and total["previous_start"] is None
    monkeypatch.setattr(meta_analysis,"structured_review",lambda data,instructions:{"summary":json.dumps(data),"model":"test"})
    for objective in meta_analysis.OBJECTIVES:
        response=meta_analysis.analyze(result,"Ads and creative",objective)
        assert "Private" not in response["summary"] and "acct" not in response["summary"]


def test_paid_link():
    url=paid_link("https://okoostore.com/products/watch?variant=1&email=test","instagram","c","1")
    assert "utm_campaign=c" in url and "utm_content=1" in url and "utm_medium=paid_social" in url
    assert "email" not in url
    for bad in ("https://example.org/products/watch","http://okoostore.com/products/watch","https://okoostore.com/products/watch?fbclid=x"):
        with pytest.raises(ValueError):
            paid_link(bad,"facebook","c","1")


def test_workbook_zip_equivalence_and_formula_safety():
    data={"Metrics":[{"views":0,"orders":None,"caption":"=2+2","id":"001"}],"Empty":[]}
    with ZipFile(BytesIO(package(data,True))) as z:
        row=next(csv.DictReader(StringIO(z.read("Metrics.csv").decode("utf-8-sig"))))
        assert row==dict(views="0",orders="N/A",caption="'=2+2",id="001")
    with ZipFile(BytesIO(package(data))) as z:
        xml=ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        assert not xml.findall(".//{*}f")
        assert xml.find(".//{*}c[@r='A2']/{*}v").text=="0"
        assert b"N/A" in z.read("xl/sharedStrings.xml")


def test_original_reuse_does_not_add_spend(monkeypatch):
    monkeypatch.setattr(reporting.content_repository,"social_coverage",lambda *a,**kw:[
        dict(source="facebook",external_id="post",samples={"post_media_view":(70,END),"post_media_view_organic":(0,END)})])
    report=delivery()
    pair,=reporting.linked_posts("org",report)
    assert pair["Paid spend CAD"]==10 and pair["Organic lifetime views"]==0 and pair["Combined lifetime views"]==70
    assert report["levels"]["Total"][0]["current"]["values"]["spend"]==20


@pytest.mark.parametrize("days",[7,30,90,17,None])
def test_organic_period_and_scoped_ai(days):
    f=reporting.Organic(start=END-timedelta(days=(days or 30)-1),end=END,lifetime=days is None)
    catalog={"items":[dict(id="private",external_id="post",source="facebook",published_at="2025-01-01T13:00:00Z",
                           title="Private caption")],"sources":[]}
    page={"page":[dict(day=str(END),page_id="one",metric="page_video_views_organic",basis="day",value=4,
                      api_version="v26.0",reporting_offset="-08:00",collected_at="2026-12-15T22:00:00Z")]}
    r=reporting.project(f,catalog,{},page,{},{})
    assert len(r["rows"])==1 and r["platforms"][0][reporting.VIDEO]==4
    assert r["scope"]["previous_end"]==(str(END-timedelta(days=days)) if days else None)
    evidence,labels=reporting.evidence(r,"Platforms","Awareness")
    assert "private" not in json.dumps(evidence).lower()
    selected=reporting.project(f.model_copy(update={"ids":["private"]}),catalog,{},page,{},{})
    assert selected["platforms"][0][reporting.VIDEO] is None
    assert selected["version"]!=r["version"]



def test_organic_ai_version_and_minimal_payload(monkeypatch):
    from backend import main
    from fastapi import HTTPException
    report={"version":"current","scope":{"content":["sensitive"],"platform":"Facebook"},
            "rows":[{"Content":"Private text","Content type":"private text","Platform":"Facebook",
                     "Combined views":12,"Full caption":"secret"}]}
    monkeypatch.setattr(main,"MODE","live")
    monkeypatch.setattr(main,"review_ai_enabled",lambda:True)
    monkeypatch.setattr(main,"organic_performance",lambda *args:report)
    calls=[]
    def provider(payload,instructions):
        calls.append(json.dumps(payload))
        return {"model":"simulated","summary":"Test"}
    monkeypatch.setattr(meta_analysis,"structured_review",provider)
    args=("org",reporting.Organic(start=END,end=END),"Content formats","Awareness")
    with pytest.raises(HTTPException) as changed:
        main.organic_analysis(*args,"earlier",{"role":"admin"})
    assert changed.value.status_code==409 and not calls
    result=main.organic_analysis(*args,"current",{"role":"admin"})
    assert result["version"]=="current" and len(calls)==1
    assert all(word not in calls[0].lower() for word in ("secret","private","sensitive"))
    assert "Combined views" in calls[0]
    report.update(platforms=[{"Platform":"Facebook","Content published":10}],previous=[],
                  observed_summary=[{"Platform":"Facebook","Basis":"Previous observed",
                                     "Combined views":262,"Combined views coverage":"11/11"},
                                    {"Platform":"Facebook","Basis":"Period observed","Combined views":100}])
    result=main.organic_analysis("org",args[1],"Platforms","Awareness","current",{"role":"admin"})
    assert END.isoformat() in result["summary"] and "262 (11/11 posts)" in result["summary"]
    assert "Facebook scope" in result["summary"] and "262" not in calls[-1] and "100" in calls[-1]


def test_daily_contacts_exclude_other_items_and_unknown_sources():
    data={"enquiries":[dict(day=str(END),source="facebook",external_id=k,count=1) for k in ("a","b",None)]}
    series={}
    reporting.add_daily(series,[data],["Facebook"],[{"Platform":"Facebook","Platform ID":"b"}],True)
    assert series=={"Facebook · Verified organic enquiries":{str(END):1}}


def test_export_tracking_link_drops_unrelated_parameters():
    url="https://okoostore.com/products/watch?email=private&utm_source=instagram&variant=2#private"
    assert reporting.export_link(url)=="https://okoostore.com/products/watch?utm_source=instagram&variant=2"


def test_trailing_sync_cutoff_and_export_rates():
    report=delivery(end=END+timedelta(days=1))
    total=list(export_rows(report,"Platforms"))[-1]
    assert total["delivery_through"]==str(END) and not total["current_complete"]
    assert [total[k] for k in ("ctr","link_ctr","cpc","link_cpc","cpm")]==[.05,0,2,None,100]
    assert "ctr" in total["current_partial"] and total["ctr_change"] is None
    rows=[dict(day=str(END),kind="",objective="",spend=1,clicks=2,impressions=10)]
    assert paid.aggregate(rows,False)["values"]["ctr"] is None
    assert paid.aggregate(rows+[dict(rows[0],clicks=None)],False,covered_rows=True)["values"]["ctr"] is None
