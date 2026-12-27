"""Hourly discovery of recent posts and age-based checkpoints.

Daily discovery and lifetime sync continue in content_jobs. Run just before target
ages, recording actual collection times even if the counters have not changed.
"""
from datetime import datetime, timedelta, timezone
from uuid import UUID
import re

import httpx

from backend.config import MODE
from backend.content_jobs import environment
from backend import content_repository as repo
from backend.connectors import instagram
from backend.connectors.content import facebook_posts, ContentError, facebook_metrics, facebook_video_reference
from backend.organic_observations import WINDOWS, observations
from backend.organic_scope import REPORT_ZONE, utc
from backend.repositories import database


def due(published, now, previous=None):
    stamp = utc(published)
    if not stamp:
        return False
    for hours in WINDOWS:
        target = stamp + timedelta(hours=hours)
        lower = target - timedelta(hours=1)
        if lower <= now < target and (not previous or previous < lower):
            return True
    return False


def read(client, source, item, version, credential):
    if source == "instagram":
        return instagram.insights(client,item["external_id"],credential,version,item["data"].get("content_type"))
    states, diagnostics = {}, {}
    kind, video = facebook_video_reference(item.get("url") or "")
    values = facebook_metrics(client,item["external_id"],credential,version,
                              availability=states,diagnostics=diagnostics,
                              video_id=item["data"].get("video_id") or video,
                              content_type=kind or item["data"].get("content_type"))
    return dict(values,availability=states,diagnostics=diagnostics,source="Facebook Graph API",
                object_type="post",period="lifetime")


def missing_discovery(cur, org, source, account, version):
    """One initial field check per recent object. An unsuccessful field also counts as attempted."""
    field="total_views" if source=="instagram" else "post_video_retention_graph"
    cur.execute("""select i.id from marketing_content_items i
        where i.organization_id=%s and i.source=%s and i.source_account=%s and i.active
        and i.published_at between now()-interval '14 days' and now()-interval '1 hour'
        and (i.data->>'content_type'='reel' or (i.source='instagram' and i.data->>'content_type' in ('photo','carousel','video')))
        and not exists (select 1 from marketing_content_metric_snapshots s
            where s.organization_id=i.organization_id and s.item_id=i.id and s.api_version=%s
            and (s.metrics->'availability' ? %s or s.observed_at>=now()-interval '1 hour'))
        order by i.published_at desc limit 8""",(org,source,account,version,field))
    return {row["id"] for row in cur.fetchall()}


def collect(client, org, source, account, credential, version):
    if not credential or not re.fullmatch(r"[0-9]+",account or ""):
        return 0, 1
    # First page only. A partial catalog must never deactivate older posts.
    from psycopg2.extras import Json
    discover = instagram.media if source=="instagram" else facebook_posts
    failures = 0
    try:
        recent=list(discover(client,account,credential,version,recent=True))
        with database() as cur:
            for row in recent:
                stamp=utc(row.get("published_at"))
                if stamp and datetime.now(timezone.utc)-timedelta(hours=7)<=stamp<=datetime.now(timezone.utc):
                    cur.execute("""insert into marketing_content_items
                        (organization_id,source,source_account,external_id,title,url,published_at,data)
                        values (%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing""",
                        (org,source,account,row["external_id"],row["title"],row["url"],stamp,Json(row["data"])))
    except (ContentError,httpx.HTTPError,ValueError,KeyError,TypeError):
        failures=1
    with database() as cur:
        repo.metric_cooldown(client,cur,org,source,account,version)
        items = repo.read_items(cur,org,source,account)
        cur.execute("""select item_id,max(observed_at) as last from marketing_content_metric_snapshots
                       where organization_id=%s and observed_at >= now()-interval '1 hour'
                       group by item_id""",(org,))
        last = {r["item_id"]:r["last"] for r in cur.fetchall()}
        # Limit catch-up to one off-peak run per day, even on complete API failure.
        missing = missing_discovery(cur,org,source,account,version) if datetime.now(timezone.utc).hour==4 else set()
    imported, failed = 0, failures
    now_utc=datetime.now(timezone.utc)
    targets=[i for i in items if due(i["published_at"],now_utc,last.get(i["id"]))]
    scheduled_ids={i["id"] for i in targets}
    targets.extend(i for i in items if i["id"] in missing-scheduled_ids)
    for item in targets:
        try:
            metrics = read(client,source,item,version,credential)
            now = datetime.now(REPORT_ZONE)
            sample = dict(metrics=metrics,observed_at=now,api_version=version)
            if not observations(source,[sample],now.date()):
                failed += 1
            else:
                with database() as cur:
                    repo.write_snapshot(cur,org,item["id"],now.date(),version,metrics,checkpoint=True)
                imported += 1
            if set(metrics["availability"].values()) & {"Authentication failed","Rate limited"}:
                failed = max(1, failed)
                break
        except (ContentError,httpx.HTTPError,ValueError,KeyError,TypeError):
            failed += 1
    return imported,failed


def record_scan(org, source, outcome):
    imported, failures = outcome
    status = ("partial" if imported else "failed") if failures else "succeeded"
    repo.sync_status(org, source+"_checkpoints", status, imported,
                     "Hourly discovery and due snapshots. "+("Incomplete scan." if failures else "Only due readings counted."))
    return outcome


def checkpoints():
    org = str(UUID(environment("CONTENT_ORGANIZATION_ID")))
    version = environment("CONTENT_META_API_VERSION","v26.0")
    if MODE!="live" or version!="v26.0":
        raise ValueError("Check mode and reviewed Graph version.")
    page = environment("CONTENT_META_PAGE_ID")
    token = environment("CONTENT_META_PAGE_ACCESS_TOKEN")
    with database() as lock, httpx.Client(timeout=30, follow_redirects=False) as client:
        lock.execute("select pg_try_advisory_xact_lock(hashtextextended(%s,0)) as acquired",(f"content:{org}",))
        if not lock.fetchone()["acquired"]:
            return 0
        fb = record_scan(org,"facebook",collect(client,org,"facebook",page,token,version))
        print("Facebook checkpoint observations and failures",fb)
        if environment("CONTENT_INSTAGRAM_SYNC_ENABLED").lower()!="true":
            return int(bool(fb[1]))
        fallback = environment("CONTENT_INSTAGRAM_ACCESS_TOKEN")
        def identify(auth):
            return (environment("CONTENT_INSTAGRAM_ACCOUNT_ID") or instagram.account(client,page,auth,version),auth)
        try:
            account,credential = instagram.authorized_read(token or fallback,fallback,identify)
            ig = collect(client,org,"instagram",account,credential,version)
        except (ContentError,httpx.HTTPError,ValueError,KeyError,TypeError):
            ig = (0,1)
        record_scan(org,"instagram",ig)
        print("Instagram checkpoint observations and failures",ig)
        return int(bool(fb[1] or ig[1]))


def scheduled(now=None):
    """Use one Render environment. The daily job already collects both platforms."""
    now = now or datetime.now(timezone.utc)
    if now.astimezone(timezone.utc).hour == 20:
        from backend import content_jobs
        print("Daily content and advertising sync (20 UTC)", flush=True)
        return content_jobs.main([])
    print("Hourly organic checkpoint scan", flush=True)
    return checkpoints()


if __name__=="__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--scheduled", action="store_true")
    scheduled_run = parser.parse_args().scheduled
    result = scheduled() if scheduled_run else checkpoints()
    if scheduled_run and MODE == "live":
        try:
            from backend.human_sessions import scheduled as sync_humans
            sync_humans()
        except Exception:
            print("Shopify session check unavailable.")
        try:
            from backend.meta_spend_audit import requested
            requested(environment("META_ADS_ORGANIZATION_ID"))
        except Exception:
            print("Meta reporting audit unavailable.")
        try:
            from backend.meta_reach import pending
            pending(environment("META_ADS_ORGANIZATION_ID"))
        except Exception:
            print("Meta reach queue unavailable.")
        try:
            from backend.conversion_review import requested
            requested(environment("META_ADS_ORGANIZATION_ID"))
        except Exception:
            print("Conversion review unavailable.")
    raise SystemExit(result)
