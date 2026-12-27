from collections import defaultdict
from contextlib import contextmanager, nullcontext

from backend.organic_scope import article_activity, organic_post
from contextvars import ContextVar
from urllib.parse import parse_qs, urlsplit

from psycopg2.extras import Json, execute_values

from backend.repositories import database

PILOT = "citizen_eco_drive_vs_automatic"
PILOT_PATH = "/blogs/journal/citizen-eco-drive-vs-automatic"
PILOT_UTM = {"utm_source": "facebook", "utm_medium": "organic_social", "utm_campaign": PILOT}


def url_key(url):
    parsed = urlsplit(url)
    return (parsed.hostname or "").removeprefix("www."), parsed.path.rstrip("/")


def link_utm(url):
    query = parse_qs(urlsplit(url).query)
    return {key: query[key][0] for key in (*PILOT_UTM, "utm_content") if query.get(key)}


def write_items(cur, org, source, source_account, items):
    if items:
        execute_values(cur, """
            insert into marketing_content_items
                (organization_id,source,source_account,external_id,title,url,published_at,data) values %s
            on conflict (organization_id,source,source_account,external_id) do update set
                title=excluded.title,url=excluded.url,published_at=excluded.published_at,
                data=coalesce(jsonb_strip_nulls(jsonb_build_object('indexing', marketing_content_items.data->'indexing')),
                              '{}'::jsonb) || excluded.data,active=true
        """, [(org, source, source_account, item["external_id"], item["title"], item["url"],
               item["published_at"], Json(item["data"])) for item in items])
    cur.execute("""
        update marketing_content_items set active=false where organization_id=%s and source=%s and source_account=%s
        and active and not (external_id=any(%s::text[]))
    """, (org, source, source_account, [item["external_id"] for item in items]))


def read_items(cur, org, source, source_account):
    cur.execute("""
        select id, external_id, url, published_at, data from marketing_content_items
        where organization_id=%s and source=%s and source_account=%s and active order by id
    """, (org, source, source_account))
    return cur.fetchall()


def associate(cur, org, shop, page):
    articles = {url_key(item["url"]): item for item in read_items(cur, org, "shopify", shop)}
    posts = read_items(cur, org, "facebook", page)
    pilot = next((item for (_, path), item in articles.items() if path == PILOT_PATH), None)
    if pilot:
        cur.execute("""
            insert into marketing_content_campaigns values (%s,%s,%s) on conflict do nothing
        """, (org, PILOT, "Citizen Eco-Drive vs Automatic"))
        cur.execute("insert into marketing_content_campaign_items values (%s,%s,%s) on conflict do nothing",
                    (org, PILOT, pilot["id"]))
    for post in posts:
        for url in post["data"].get("links", []):
            article = articles.get(url_key(url))
            if not article:
                continue
            utm = link_utm(url)
            cur.execute("""
                insert into marketing_content_links values (%s,%s,%s,%s,%s) on conflict do nothing
            """, (org, post["id"], article["id"], url, Json(utm)))
            if pilot and article["id"] == pilot["id"] and all(utm.get(key) == val for key, val in PILOT_UTM.items()):
                cur.execute("insert into marketing_content_campaign_items values (%s,%s,%s) on conflict do nothing",
                            (org, PILOT, post["id"]))


def article_utms(cur, org, article_id):
    cur.execute("""
        select distinct utm from marketing_content_links
        where organization_id=%s and article_id=%s and utm->>'utm_source'='facebook'
          and utm->>'utm_medium'='organic_social' and utm ? 'utm_campaign'
    """, (org, article_id))
    return [row["utm"] for row in cur.fetchall()]


def write_daily(cur, org, item_id, source_account, reports, start, end, rows):
    # Each call replaces only a fully fetched window for one article and source.
    cur.execute("""
        delete from marketing_content_daily_metrics where organization_id=%s and item_id=%s
        and source_account=%s and report=any(%s) and day between %s and %s
    """, (org, item_id, source_account, reports, start, end))
    if rows:
        execute_values(cur, """
            insert into marketing_content_daily_metrics
                (organization_id,item_id,source_account,report,day,segment,timezone,currency,metrics) values %s
        """, [(org, item_id, source_account, row["report"], row["day"], row["segment"], row["timezone"],
               row["currency"], Json(row["metrics"])) for row in rows])


_manual_runs = ContextVar("manual_content_runs", default=None)


@contextmanager
def collect_sync_results():
    """Report only the records committed by this request, even for concurrent admins."""
    results = {}
    token = _manual_runs.set(results)
    try:
        yield results
    finally:
        _manual_runs.reset(token)


def sync_status(org, source, status, records=0, message=None):
    results = _manual_runs.get()
    origin = "Manual" if results is not None else "Worker"
    with database() as cur:
        cur.execute("""
            insert into marketing_content_sync_runs (organization_id,source,status,records,message)
            values (%s,%s,%s,%s,%s)
        """, (org, source, status, records, f"[{origin}] {message or ''}".strip()))
    if results is not None:
        results[source] = {"status": status, "message": message, "records": records}


def write_snapshot(cur, org, item_id, day, version, metrics, *, checkpoint=False):
    scope = (org, item_id, day, version)
    payload = Json(metrics)
    if checkpoint:
        cur.execute("""insert into marketing_content_metric_snapshots
                       (organization_id,item_id,observed_day,api_version,metrics,observed_at)
                       values (%s,%s,%s,%s,%s,clock_timestamp())""", (*scope,payload))
        return
    cur.execute("""
        insert into marketing_content_metric_snapshots
            (organization_id,item_id,observed_day,api_version,metrics,observed_at)
        select %s,%s,%s,%s,%s,clock_timestamp()
        where %s::jsonb is distinct from (
            select metrics from marketing_content_metric_snapshots
            where organization_id=%s and item_id=%s and observed_day=%s and api_version=%s
            order by observed_at desc limit 1
        )
    """, (*scope, payload, payload, *scope))


def catalog(org):
    with database() as cur:
        cur.execute("select slug,name from marketing_content_campaigns where organization_id=%s order by name", (org,))
        campaigns = cur.fetchall()
        cur.execute("""
            select i.id,i.title,i.source,i.source_account,i.external_id,i.url,i.published_at,i.active,
                coalesce(array_agg(c.campaign_slug) filter (where c.campaign_slug is not null), '{}') as campaigns
            from marketing_content_items i left join marketing_content_campaign_items c
                on (i.organization_id,i.id)=(c.organization_id,c.item_id)
            where i.organization_id=%s group by i.organization_id,i.id order by i.published_at desc
        """, (org,))
        items = cur.fetchall()
        cur.execute("""
            select distinct on (source) source,status,records,
                case when left(message,8) in ('[Manual]','[Worker]') then nullif(trim(substr(message,9)),'')
                     else message end as message,finished_at,
                case when source='facebook_view_backfill' then 'One-time catch-up'
                     when status='skipped' then 'Unavailable'
                     when finished_at < now() - case when source like '%%_checkpoints' then interval '3 hours'
                                                     else interval '48 hours' end then 'Stale'
                     when status='failed' then 'Check last success'
                     when status='partial' then 'Partial' else 'Current' end as freshness,
                case when message like '[Manual]%%' then 'Manual'
                     when message like '[Worker]%%' then 'Worker' else 'Unrecorded' end as execution,
                max(finished_at) filter (where status='skipped') over (partition by source) as last_skipped_at,
                first_value(case when status='skipped' then message end)
                    over (partition by source order by finished_at desc) as latest_skip_reason,
                max(finished_at) filter (where status='succeeded') over (partition by source) as last_success_at
            from marketing_content_sync_runs where organization_id=%s
            order by source,(status='skipped'),finished_at desc
        """, (org,))
        return {"campaigns": campaigns, "items": items, "sources": cur.fetchall()}


def organic_summary(org, start, end):
    with database() as cur:
        cur.execute("""
            select d.report,d.source_account,d.currency,d.timezone,d.segment,d.metrics
            from marketing_content_daily_metrics d
            join marketing_content_items i on (i.organization_id,i.id)=(d.organization_id,d.item_id)
            where d.organization_id=%s and i.source='shopify' and d.day between %s and %s
                and d.report in ('ga4_traffic','gsc_page')
        """, (org, start, end))
        groups = defaultdict(list)
        for r in article_activity(cur.fetchall()):
            groups[r["report"], r["traffic_scope"], r["source_account"], r["currency"], r["timezone"]].append(r)
    result = []
    for (report, scope, account, currency, zone), rows in groups.items():
        summary = {"report": report, "traffic_scope": scope, "source_account": account,
                   "currency": currency, "timezone": zone, "scope": "organic"}
        for label, key in (("article_views", "screenPageViews"), ("landing_sessions", "sessions"),
                           ("search_clicks", "clicks"), ("search_impressions", "impressions")):
            values = [row["metrics"].get(key) for row in rows]
            summary[label] = sum(values) if None not in values else None
        result.append(summary)
    return result


def social_coverage(org, start, end, *, cursor=None, samples=False):
    """Publication cohort. Optionally include independently verified lifetime samples."""
    from backend.overview_samples import extra_samples
    from backend.organic_scope import FB_VIEW, IG_ORGANIC, social_metrics
    with (nullcontext(cursor) if cursor is not None else database()) as cur:
        cur.execute("""
            select i.source, i.external_id, s.observed_at, s.api_version, s.metrics
            from marketing_content_items i left join marketing_content_metric_snapshots s
                on s.organization_id=i.organization_id and s.item_id=i.id
                and s.observed_at >= i.published_at
                and (s.observed_at at time zone 'America/Toronto')::date <= %s
            where i.organization_id=%s and i.source in ('facebook','instagram')
                and (i.published_at at time zone 'America/Toronto')::date between %s and %s
            order by s.observed_at desc nulls last, s.api_version desc
        """, (end, org, start, end))
        # The detailed report retains the most recent verified sample per
        # metric, even when the latest attempt did not return every metric.
        items = {}
        for row in cur.fetchall():
            source, identifier = row["source"], row["external_id"]
            key = (source, identifier)
            if key not in items:
                items[key] = {"source": source, "external_id": identifier,
                              "expected": sorted(IG_ORGANIC) if source == "instagram" else [FB_VIEW],
                              "verified": set(), "observed_at": row["observed_at"], "api_version": row["api_version"]}
            verified = items[key]["verified"]
            if samples or len(verified) < len(items[key]["expected"]):
                values = social_metrics(source, row)
                if samples:
                    for name, value in {**values, **extra_samples(source, row)}.items():
                        items[key].setdefault("samples", {}).setdefault(name, (value, row["observed_at"]))
                verified.update(values)
        return [{**item, "verified": sorted(item["verified"])} for item in items.values()]


def organic_post_summary(org, start, end):
    """One latest observation per Facebook item published in the Toronto date cohort."""
    with database() as cur:
        cur.execute("""
            select i.id, s.metrics, s.observed_at, s.api_version
            from marketing_content_items i
            left join lateral (
                select metrics, observed_at, api_version from marketing_content_metric_snapshots
                where organization_id=i.organization_id and item_id=i.id
                    and (observed_at at time zone 'America/Toronto')::date <= %s
                order by observed_at desc limit 1
            ) s on true
            where i.organization_id=%s and i.source='facebook'
                and (i.published_at at time zone 'America/Toronto')::date between %s and %s
            order by i.id
        """, (end, org, start, end))
        return [organic_post(r) for r in cur.fetchall()]


def details(org, item_id, start, end):
    with database() as cur:
        cur.execute("select data, external_id, source from marketing_content_items where organization_id=%s and id=%s",
                    (org, item_id))
        item = cur.fetchone()
        if not item:
            return None
        cur.execute("""
            select report,source_account,day,segment,timezone,currency,metrics
            from marketing_content_daily_metrics where organization_id=%s and item_id=%s
            and day between %s and %s order by day,report,segment
        """, (org, item_id, start, end))
        daily = cur.fetchall()
        cur.execute("""
            select (observed_at at time zone 'America/Toronto')::date as observed_day,
                   observed_at,api_version,metrics from marketing_content_metric_snapshots
            where organization_id=%s and item_id=%s order by observed_at desc
        """, (org, item_id))
        latest = cur.fetchall()
        snapshots = [r for r in reversed(latest) if start <= r["observed_day"] <= end]
        lifetime_snapshots = [r for r in latest if r["observed_day"] <= end][:1]
        cur.execute("""
            select l.url,l.utm,i.title as article,p.title as post from marketing_content_links l
            join marketing_content_items i on (i.organization_id,i.id)=(l.organization_id,l.article_id)
            join marketing_content_items p on (p.organization_id,p.id)=(l.organization_id,l.post_id)
            where l.organization_id=%s and (l.post_id=%s or l.article_id=%s) order by l.url
        """, (org, item_id, item_id))
        links = cur.fetchall()
        tagged_landing = []
        if links:
            cur.execute("""
                select distinct d.item_id,d.day,d.source_account,d.currency,d.timezone,d.segment,d.metrics
                from marketing_content_links l
                join marketing_content_daily_metrics d
                  on (d.organization_id,d.item_id)=(l.organization_id,l.article_id)
                where l.organization_id=%s and l.post_id=%s and d.report='ga4_facebook'
                  and d.day between %s and %s
                  and l.utm->>'utm_source'='facebook' and l.utm->>'utm_medium'='organic_social'
                  and coalesce(l.utm->>'utm_content','')<>'' and not (l.utm ? 'utm_term')
                  and (case when d.report='ga4_facebook' then d.segment::jsonb end)=l.utm
                  and not exists (
                    select 1 from marketing_content_links other
                    where (other.organization_id,other.article_id)=(l.organization_id,l.article_id)
                      and other.post_id<>l.post_id and (other.utm - 'utm_term')=l.utm
                  )
                order by d.day,d.source_account,d.segment
            """, (org, item_id, start, end))
            tagged_landing = cur.fetchall()
        data = item["data"]
        review_fields = ("message", "hashtags", "links", "tags", "handle", "blog", "image", "updatedAt",
                         "seo_title", "meta_description", "canonical_url", "social_title", "social_description",
                         "seo_status", "seo_checked_at", "indexing", "content_type", "media_reference", "video_id")
        return {"source": item["source"], "history": latest, "daily": daily, "snapshots": snapshots, "lifetime_snapshots": lifetime_snapshots,
                "latest_lifetime": max(latest, key=lambda r: r["observed_at"], default=None),
                "links": links, "tagged_landing": tagged_landing,
                "metadata": {"external_id": item["external_id"],
                             **{field: data[field] for field in review_fields if field in data}}}


def linked_entities(org, slug):
    with database() as cur:
        cur.execute("""
            select label,shopify_product_gid from marketing_content_products
            where organization_id=%s and campaign_slug=%s order by label
        """, (org, slug))
        products = cur.fetchall()
        cur.execute("""
            select c.data->>'name' as name,c.data->>'status' as status,c.resource
            from marketing_content_ad_campaigns l join marketing_campaigns c
              on (c.organization_id,c.account_id,c.resource)=(l.organization_id,l.ad_account_id,l.ad_campaign_resource)
            where l.organization_id=%s and l.campaign_slug=%s order by name
        """, (org, slug))
        return {"products": products, "ads": cur.fetchall()}

def metric_cooldown(client,cur,org,source,account,version):
    """Suppress explicit unsupported results for this object/version for seven days."""
    if not hasattr(cur,"execute") or not hasattr(client,"get"):
        return
    cur.execute("""select distinct external_id,data->>'video_id' as video,field.key
        from marketing_content_metric_snapshots s join marketing_content_items i
        on i.organization_id=s.organization_id and i.id=s.item_id
        cross join lateral jsonb_each_text(s.metrics->'availability') field
        where s.organization_id=%s and i.source=%s and i.source_account=%s
        and s.api_version=%s and s.observed_at>=now()-interval '7 days'
        and field.value='Unsupported metric'""",(org,source,account,version))
    client.meta_cooldown={}
    for row in cur.fetchall():
        for key in (row["external_id"],row["video"]):
            if key:
                client.meta_cooldown.setdefault(key,set()).add(row["key"])
