"""One-time catch-up for Facebook posts without a complete view breakdown.

Invoke within the existing worker. Regular refreshes use the daily and hourly
collectors. Each sparse snapshot is a new reading, never a backdated estimate.
"""
from datetime import datetime
from uuid import UUID

import httpx

from backend import content_repository as repo
from backend.config import MODE
from backend.connectors.content import facebook_metrics
from backend.content_jobs import environment
from backend.organic_scope import REPORT_ZONE, FB_VIEW
from backend.repositories import database
from backend.suite import view_alias


def catch_up(social=False, comments=False):
    org = str(UUID(environment("CONTENT_ORGANIZATION_ID")))
    page = environment("CONTENT_META_PAGE_ID")
    token = environment("CONTENT_META_PAGE_ACCESS_TOKEN")
    version = environment("CONTENT_META_API_VERSION","v26.0")
    if MODE != "live" or not page.isdecimal() or not token or version != "v26.0":
        raise ValueError("Check the Facebook worker configuration.")
    with database() as lock, httpx.Client(timeout=30,follow_redirects=False) as client:
        lock.execute("select pg_try_advisory_xact_lock(hashtextextended(%s,0)) as ok",(f"content:{org}",))
        if not lock.fetchone()["ok"]:
            print("Content sync busy. No catch-up attempted.")
            return
        posts = repo.read_items(lock,org,"facebook",page)
        lock.execute("""select distinct item_id,metrics->>'view_post_id' as view_post_id from marketing_content_metric_snapshots
            where organization_id=%s and api_version=%s and metrics->>'breakdown'='is_from_ads'
            and metrics->>'source'='Facebook Graph API' and metrics->>'period'='lifetime'
            and jsonb_typeof(metrics->'post_media_view_organic')='number'
            and jsonb_typeof(metrics->'post_media_view_paid')='number'
            and jsonb_typeof(metrics->'post_media_view')='number'""",(org,version))
        done = {(r["item_id"],r.get("view_post_id")) for r in lock.fetchall()}
        if social or comments:
            lock.execute("""select distinct item_id from marketing_content_metric_snapshots
                where organization_id=%s and api_version=%s and metrics->>'source'='Facebook Graph API'
                and metrics ? 'social_post_id' and metrics ? %s""",(org,version,"comments" if comments else "reaction_categories"))
            seen = {r["item_id"] for r in lock.fetchall()}
            pending = [p for p in posts if p["id"] not in seen]
        else:
            pending = [p for p in posts if (p["id"],view_alias(p.get("external_id"))) not in done]
        if not pending:
            print("No pending Facebook readings.")
            return
        saved = complete = comment_count = share_count = 0
        for post in pending:
            states, diagnostics = {}, {}
            values = facebook_metrics(client,post["external_id"],token,version,views_only=not (social or comments),
                                      social_only=social,comments_only=comments,
                                      availability=states,diagnostics=diagnostics)
            if values:
                payload = dict(values,availability=states,diagnostics=diagnostics,
                               source="Facebook Graph API",period="lifetime",object_type="post")
                with database() as cur:
                    repo.write_snapshot(cur,org,post["id"],datetime.now(REPORT_ZONE).date(),version,payload)
                saved += 1
                if comments:
                    comment_count += "comments" in values
                    share_count += "shares" in values
                    complete += "social_interactions" in values
                elif social:
                    complete += "reaction_categories" in values
                else:
                    complete += all(k in values for k in (FB_VIEW,"post_media_view_paid","post_media_view"))
            if {"Authentication failed","Rate limited"}.intersection(states.values()):
                break
        status = "succeeded" if complete == len(pending) else "partial" if saved else "failed"
        note = f"Facebook view catch-up. Complete readings {complete}/{len(pending)}."
        if social:
            note = f"Complete Facebook reaction categories {complete}/{len(pending)}. Other fields have independent coverage."
        source = "facebook_reactions" if social else "facebook_view_backfill"
        if comments:
            source = "facebook_social_backfill"
            note = (f"Facebook publications {len(pending)}, comments {comment_count}, shares {share_count}, "
                    f"complete social totals {complete}.")
        repo.sync_status(org,source,status,saved,note)
        print(status,note)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--social",action="store_true")
    group.add_argument("--comments",action="store_true")
    args = parser.parse_args()
    catch_up(args.social,args.comments)
