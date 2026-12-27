from contextlib import contextmanager
from datetime import date, timedelta
from uuid import uuid4
import os
import psycopg2
from psycopg2.extras import RealDictCursor
import pytest
from backend import content_repository as repo, overview, organic_checkpoints, meta_performance as mp
from backend.metrics import completed_window, previous_period
from backend.organic_scope import local_day, MEDIA
from backend.organic_observations import measure


@pytest.mark.parametrize("days",[7,30,90])
def test_completed(days):
    today = date(2027,1,2)
    start,end = completed_window(f"Last {days} days",today)
    assert end == date(2027,1,1) and (end-start).days+1 == days
    assert completed_window("Lifetime",today)==(None,end)


@pytest.mark.parametrize("start,end,prior",[
    ("12-19","12-25","12-12"),("12-14","12-23","12-04"),("12-01","12-24","11-07"),
    ("11-27","12-03","11-20"),("12-25","12-25","12-24")])
def test_dates(start,end,prior):
    a,b,c = [date.fromisoformat("2026-"+s) for s in (start,end,prior)]
    assert previous_period(a,b)==(c,a-timedelta(days=1))


@pytest.mark.parametrize("day,upper", [("03-08","03-09T04:00:00Z"),("11-01","11-02T05:00:00Z")])
def test_dst_cutoff(day,upper):
    d = date.fromisoformat("2026-"+day)
    assert local_day("2026-"+upper)==d+timedelta(days=1)
    row = {"Platform":"Instagram"}
    measure(row,[("2026-"+day+"T10:00:00Z",{MEDIA:2}),("2026-"+day+"T23:00:00Z",{MEDIA:3}),
                 ("2026-"+upper,{MEDIA:5})],d,d,True)
    assert row[MEDIA]==3


@pytest.mark.parametrize("a,b,result",[(120,100,.2),(80,100,-.2),(0,100,-1),(100,0,None),(0,0,None),(None,100,None),(100,None,None)])
def test_change(a,b,result):
    def sample(v,ok=True):
        return mp.aggregate([{"day":"2026-12-25","spend":v,"kind":"ad","objective":"Sales"}],ok)
    assert mp.change(sample(a),sample(b))[1].get("spend")==result
    assert "spend" not in mp.change(sample(a),sample(b,False))[1]


@pytest.mark.skipif(not os.getenv("TEST_CONTENT_DATABASE_URL"),reason="requires migrated local database")
def test_worker_history(monkeypatch):
    conn = psycopg2.connect(os.environ["TEST_CONTENT_DATABASE_URL"])
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            @contextmanager
            def local():
                yield cur
            monkeypatch.setattr(repo,"database",local)
            org = str(uuid4())
            cur.execute("insert into marketing_organizations(id,name) values (%s,'Scope test')",(org,))
            repo.sync_status(org,"facebook","succeeded",12)
            cur.execute("update marketing_content_sync_runs set finished_at=now()-interval '2 hours' where organization_id=%s",(org,))
            with repo.collect_sync_results() as result:
                repo.sync_status(org,"facebook","skipped",message="Disabled on service")
            assert result["facebook"]["status"]=="skipped"
            assert overview.runs(cur,org,{})["facebook"]["status"]=="succeeded"
            organic_checkpoints.record_scan(org,"facebook",(2,1))
            organic_checkpoints.record_scan(org,"instagram",(0,1))
            sources = {r["source"]:r for r in repo.catalog(org)["sources"]}
            fb = sources["facebook"]
            assert fb["execution"]=="Worker" and fb["records"]==12 and fb["last_success_at"]
            assert fb["message"] is None
            assert "[Manual]" in fb["latest_skip_reason"]
            assert sources["facebook_checkpoints"]["status"]=="partial"
            assert sources["instagram_checkpoints"]["status"]=="failed"
    finally:
        conn.rollback()
        conn.close()
