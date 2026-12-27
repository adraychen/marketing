from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
import httpx
import pytest
from backend import facebook_views, organic_observations as obs, reel_report
from backend.connectors.content import facebook_metrics, media_view_segments
from backend.organic_scope import MEDIA, FB_VIEW


@pytest.mark.parametrize("organic,paid", [("0","1"), (False,True), (0,1), ("false","true")])
def test_split(organic,paid):
    rows=[{"is_from_ads":organic,"value":7},{"is_from_ads":paid,"value":0}]
    assert media_view_segments({"values":rows})=={"non_ad":7,"ad":0}
    assert media_view_segments({"values":rows[:1]})=={"non_ad":7}
    assert media_view_segments({"values":rows[1:]})=={"ad":0}
    assert media_view_segments({"values":rows+[dict(rows[0],value=2)]})=={"ad":0}
    assert media_view_segments({"values":[{"value":7}]})=={}


@pytest.mark.parametrize("combined,organic,paid",[(17,17,0),(8,7,0),(0,0,0),(100,10,90)])
def test_worker_projection(combined,organic,paid):
    def reply(req):
        assert req.url.path=="/v26.0/42_1/insights"
        assert req.url.params["metric"]=="post_media_view" and req.url.params["period"]=="lifetime"
        values=[{"value":combined}]
        if "breakdown" in req.url.params:
            assert req.url.params["breakdown"]=="is_from_ads"
            values=[{"value":paid,"is_from_ads":"1"},{"value":organic,"is_from_ads":"0"}]
        return httpx.Response(200,json={"data":[{"name":"post_media_view","period":"lifetime","values":values}]})
    states={}
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        raw=facebook_metrics(client,"42_1","test","v26.0",availability=states,views_only=True)
    raw.update(source="Facebook Graph API",object_type="post",period="lifetime",availability=states)
    d=date(2026,12,20)
    stamp=datetime(2026,12,20,15,tzinfo=timezone.utc)
    samples=obs.observations("facebook",[dict(metrics=raw,observed_at=stamp,api_version="v26.0")],d)
    row={"Platform":"Facebook","Publication date (UTC)":"2026-12-15T10:00:00Z"}
    obs.measure(row,samples,d,d,True)
    assert (row[MEDIA],row["Paid views"],row["Combined views"])==(organic,paid,combined)
    assert reel_report.view_check(row)==("Matched" if organic+paid==combined else "Reported totals differ")


def test_cover_views_use_parent():
    def reply(req):
        assert req.url.path=="/v26.0/1448087135051498_122118569349534005/insights"
        return httpx.Response(200,json={"data":[{"name":"post_media_view","values":[{"value":0}]}]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        raw=facebook_metrics(client,"1448087135051498_1845299693477967","test","v26.0",views_only=True)
    assert raw["view_post_id"]=="1448087135051498_122118569349534005"
    assert raw["post_media_view"]==0 and "post_media_view_paid" not in raw


def test_catchup_idempotent(monkeypatch):
    db=MagicMock()
    lock=db.return_value.__enter__.return_value
    lock.fetchone.return_value={"ok":True}
    lock.fetchall.return_value=[{"item_id":"a"}]
    monkeypatch.setattr(facebook_views,"database",db)
    monkeypatch.setattr(facebook_views,"MODE","live")
    monkeypatch.setattr(facebook_views,"environment",lambda k,default=None:default or ("00000000-0000-0000-0000-000000000001" if k.endswith("ORGANIZATION_ID") else "42"))
    monkeypatch.setattr(facebook_views.repo,"read_items",lambda *a:[{"id":"a"}])
    mock=MagicMock()
    monkeypatch.setattr(facebook_views,"facebook_metrics",mock)
    facebook_views.catch_up()
    mock.assert_not_called()


def test_independent_csv_fallback():
    row={"Platform":"Facebook","Platform ID":"p",MEDIA:9,"Combined views":11}
    dist={"Platform":"Facebook","Platform ID":"p","CSV organic views":6,"CSV boosted views":0,
          "CSV boosted as of":"2026-12-19T18:00:00Z"}
    report=dict(suite={"Distribution":[dist],"Reel performance":[]},rows=[row],platforms=[{"Platform":"Facebook"}],
                period=[],lifetime_rows=[],old=[],coverage=[])
    reel_report.select_views(report,SimpleNamespace(latest=True,snapshots=True))
    entry,=report["suite"]["Publication views"]
    assert entry["Organic views"]==9 and entry["Paid views"]==0
    assert entry["Paid source"]=="Business Suite CSV" and entry["Paid views coverage"]=="1/1"
    assert dist["View reconciliation"]=="Separate observations"
