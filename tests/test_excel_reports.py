from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from frontend.excel_organic import creative, growth, tables
from frontend.excel_reports import render, safe_url
from frontend.excel_meta import tables as paid
from frontend.reporting import _ExcelReport, package


def test_closed_windows_and_actual_ages():
    def window(age,n,status="Incomplete · observed before boundary"):
        return {"Status":status,"Actual hours":age,"Observed Organic media views":n}
    windows={"24 hours":window(23.28,26),"72 hours":window(71.8,27),
             "7 days":window(72,27,"Incomplete · window still open at cutoff"),
             "14 days":window(72,27)}
    row=growth({},windows,27,"Graph API")
    assert row["24 hours actual hours"]==23.28
    assert row["24 hours share of lifetime %"]==pytest.approx(26/27)
    assert row["Gain 24 hours to 72 hours"]==1
    assert row["7 days organic views"] is row["14 days organic views"] is None
    assert "Gain 24 hours to 72 hours" not in growth({},windows,25,"Graph API")


def test_grouped_rates_use_matched_views():
    rows=[{"Platform":"Facebook","Matched actions":a,"Matched views":v,"Engagement rate":a/v,
           "Organic Views":n,"Interactions":a} for a,v,n in [(0,100,None),(5,10,0)]]
    group=creative(rows)[0]
    assert group["Engagement rate"]==pytest.approx(5/110)
    assert group["Measured publications"]==1 and group["Organic Views"]==0


def test_xlsx_only_preserves_text_and_csv():
    pid="120250533577790543"
    caption="=1+1"+" detailed text"*180
    post={"Platform":"Facebook","Platform ID":pid,"Publication date (UTC)":"2026-12-13T19:30:00Z",
          "Published in period":True,"Content type":"reel","Organic Views":0,"Engagement Rate":5}
    scope={"start":"2026-12-13","end":"2026-12-13"}
    data={"Content":[post],"Content identifiers":[dict(post,**{"Full caption":caption,"URL":"https://example.org/p"})],
          "Platforms":[{"Platform":"Facebook","Content published":1}],"Daily":[],"Performance summary":[],
          "AI analysis":[{"Analysis":"must never appear in Excel"}],"API metric registry":[{"Raw":"technical"}]}
    book=_ExcelReport("organic",scope,data)
    assert tables(scope,data)["Daily Performance"][0]["Organic Views"] is None
    with ZipFile(BytesIO(package(book))) as z:
        assert z.testzip() is None
        assert len(ET.fromstring(z.read("xl/workbook.xml")).find("{*}sheets"))==9
        shared=z.read("xl/sharedStrings.xml").decode()
        assert pid in shared and caption in shared and "must never appear" not in shared
        sheet=ET.fromstring(z.read("xl/worksheets/sheet3.xml"))
        assert not sheet.findall(".//{*}f") and sheet.find("{*}autoFilter") is not None
        assert sheet.find(".//{*}hyperlink") is not None
        assert any(c.text=="0.05" for c in sheet.findall(".//{*}v"))
    with ZipFile(BytesIO(package(book,True))) as z:
        assert set(z.namelist())=={k+".csv" for k in data}
        assert b"must never appear" in z.read("AI analysis.csv")
    assert safe_url("https://shop.example/?token=secret&utm_source=fb")=="https://shop.example/?utm_source=fb"
    assert safe_url("javascript:alert(1)") is None


def test_delivery_totals_and_gaps():
    scope={"start":"2026-12-13","end":"2026-12-15","platform":"All Meta placements"}
    total=dict(current_rows=2,current_partial=[],current_complete=False,spend=12,ctr=.1,account_id="all")
    data={k:[] for k in ("Campaigns","Ad sets","Ads and creative","Ad types","Accounts","Ad delivery",
                          "Campaigns settings","Ad sets settings","Ads and creative settings")}
    data.update({"Performance summary":[total],"Platforms":[dict(total,item="Facebook",platform="facebook")],
        "Daily":[dict(total,item="2026-12-13"),dict(total,item="2026-12-14",spend=0,current_complete=True)],
        "Daily placements":[dict(day="2026-12-13",platform="facebook",spend=10)]})
    result=paid(scope,data)
    assert len(result)==8
    assert [r["Spend CAD"] for r in result["Daily Performance"]]==[12,0,None]
    assert ZipFile(BytesIO(render(result))).testzip() is None
