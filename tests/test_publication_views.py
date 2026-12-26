from datetime import date,datetime,timezone
from types import SimpleNamespace
import pytest
from backend import reel_report, suite
from backend.organic_scope import MEDIA

def test_cover_photo_alias_scoped_and_duplicate_safe():
    records=[dict(item=None,post="122118569349534005")]
    lookup={"1845299693477967":"cover"}
    suite.resolve(records,"other",lookup)
    assert not records[0]["item"]
    suite.resolve(records,"1448087135051498",lookup)
    assert records[0]["item"]=="cover"
    with pytest.raises(ValueError):
        suite.resolve(records+[dict(post="1845299693477967")],"1448087135051498",lookup)


@pytest.mark.parametrize("latest,reverse,api,expected",[
    (False,False,None,None),(True,True,None,None),(True,False,None,0),(True,False,4,4)])
def test_lifetime_view_precedence(latest,reverse,api,expected):
    stamp=datetime(2026,12,26,tzinfo=timezone.utc)
    item={"Platform":"Facebook","Content ID":"a","Platform ID":"p","Content type":"Reel",
          "Content":"r",MEDIA:api,"Combined views":12,"Published in period":True}
    report=dict(platforms=[{"Platform":"Facebook","Content published":1}],rows=[item],lifetime_rows=[item.copy()],
                coverage=[],period=[],old=[],linked=[])
    batch=dict(platform="facebook",account="1",batch="test",zone="UTC",observed=stamp,imported=stamp,
               reversed=reverse,preset="Detailed",records=[dict(post="p",published="date",item="a",
               values={"Views from Organic posts":0,"Views":12})])
    f=SimpleNamespace(latest=latest,snapshots=True,end=date(2026,12,24),platform="Meta")
    report["suite"]=reel_report.build(report,{"a":{"observations":[]}},[batch],{},f)
    reel_report.select_views(report,f)
    summary,=report["suite"]["Publication views"]
    assert summary["Organic views"]==expected and summary["Combined views"]==12
    assert report["suite"]["Distribution"][0]["API organic views"]==api
    assert report["lifetime_rows"][0][MEDIA]==api
