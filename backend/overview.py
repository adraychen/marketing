"""Business summary from one tenant-scoped, read-only database snapshot."""
from datetime import datetime, timedelta, timezone
from math import fsum

from backend import meta_accounts, commerce, content_repository, demo, overview_paid as paid
from backend.metrics import previous_period, ratio
from backend.organic_outcomes import outcomes
from backend.organic_scope import FB_VIEW, measurement, utc
from backend.repositories import database


def calendar(start, end):
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def history(cur, org, account_id=""):
    # Include retained facts outside the most recent successful sync windows.
    cur.execute("""with tenant as (select %s::uuid organization_id)
        select source,min(first_day) as first,max(last_day) as last from (
        select source,start_day as first_day,end_day as last_day from marketing_commerce_coverage join tenant using(organization_id)
        union all select 'shopify_orders',min(d),max(d) from (
            select (created_at at time zone 'America/Toronto')::date d from marketing_shopify_orders join tenant using(organization_id)
        ) orders
        union all select 'ga4_store',min(day),max(day) from marketing_ga4_store_daily join tenant using(organization_id)
        union all select 'ga4_channels',min(day),max(day) from marketing_channel_daily join tenant using(organization_id)
        union all select source,min((published_at at time zone 'America/Toronto')::date),
            max((published_at at time zone 'America/Toronto')::date) from marketing_content_items join tenant using(organization_id)
            where source in ('facebook','instagram') group by source
        union all select coalesce(data->>'platform','Google Ads'),synced_from,synced_through
            from marketing_ad_accounts join tenant using(organization_id)
        union all select 'Google Ads',min(day),max(day) from marketing_performance_daily
            join tenant using(organization_id) where kind='campaigns'
        union all select 'Reddit Ads',min(day),max(day) from marketing_paid_observations
            join tenant using(organization_id) where breakdown='base'
        union all select 'Meta Ads',synced_from,synced_through from marketing_meta_ads_accounts join tenant using(organization_id) where account_id=any(%s)
        union all select 'Meta Ads',min(day),max(day) from marketing_meta_ads_daily join tenant using(organization_id) where account_id=any(%s)
        union all select 'ChatGPT Ads',start_day,end_day from marketing_chatgpt_ads_reports join tenant using(organization_id)
        ) windows where first_day is not null group by source""", (org, list(meta_accounts.selected(account_id)), list(meta_accounts.selected(account_id))))
    ranges = {r["source"]: (r["first"], r["last"]) for r in cur.fetchall()}
    cur.execute("select to_regclass('public.marketing_shopify_sessions_daily') as present")
    if cur.fetchone()["present"]:
        cur.execute("""select min(day) as first,max(day) as last from marketing_shopify_sessions_daily
                       where organization_id=%s""", (org,))
        row = cur.fetchone()
        if row["first"]:
            ranges["shopify_sessions"] = (row["first"], row["last"])
    return ranges


def runs(cur, org, ranges, account_id=""):
    cur.execute("""with tenant as (select %s::uuid organization_id), runs as (
        select source,status,finished_at from marketing_content_sync_runs join tenant using(organization_id)
        union all select 'Google Ads',status,finished_at from marketing_sync_runs join tenant using(organization_id)
        union all select 'Meta Ads',status,finished_at from marketing_meta_ads_sync_runs join tenant using(organization_id) where account_id=any(%s)
        union all select 'ChatGPT Ads',status,finished_at from marketing_chatgpt_ads_sync_runs join tenant using(organization_id)
        ) select distinct on(source) source,status,
           max(finished_at) filter(where status='succeeded') over(partition by source) as success
           from runs order by source,finished_at desc""", (org,list(meta_accounts.selected(account_id))))
    result = {r["source"]: r for r in cur.fetchall()}
    # A more recent success on the other account must not mask a failure.
    cur.execute("""select distinct on(account_id) account_id,status,finished_at
                   from marketing_meta_ads_sync_runs where organization_id=%s and account_id=any(%s)
                   order by account_id,finished_at desc""", (org,list(meta_accounts.selected(account_id))))
    attempts = cur.fetchall()
    if attempts and any(r["status"] == "failed" for r in attempts):
        result.setdefault(paid.META, {})["status"] = "failed"
    result[paid.REDDIT] = result.get("reddit_ads", {})
    if "shopify_sessions" in ranges and not result.get("shopify_sessions", {}).get("success"):
        cur.execute("""select max(collected_at) as stamp from marketing_shopify_sessions_daily
                       where organization_id=%s""", (org,))
        result.setdefault("shopify_sessions", {})["success"] = cur.fetchone()["stamp"]
    return result


def status(label, source, ranges, latest, *, available, complete, note="", synced=None, zone=None):
    run = latest.get(source, {})
    stamp = utc(run.get("success") or synced)
    failed = run.get("status", "succeeded") != "succeeded"
    stale = failed or not stamp or datetime.now(timezone.utc) - stamp > timedelta(hours=12 if source == paid.REDDIT else 48)
    state = ("Unavailable" if not available else "Partially available" if not complete else
             "Available but stale" if stale else "Current and complete")
    first, last = ranges.get(source, (None, None))
    if failed:
        note = f"Latest sync {run['status']}. " + note
    elif stale and available:
        note = "Import overdue or undated. " + note
    if zone and zone != "America/Toronto":
        note += f" Days use {zone}."
    return dict(label=label, success=stamp, first=first, last=last, state=state, stale=stale,
                coverage="Complete" if complete else "Partial" if available else "Unavailable",
                sync=run.get("status") or ("succeeded" if stamp else "unknown"), note=note.strip())


def scope(data, source):
    matches = [r for r in data.get("coverage", []) if r["source"] == source]
    return matches[0] if len(matches) == 1 else {}


def store(data, days):
    shop, ga = scope(data, "shopify_orders"), scope(data, "ga4_store")
    orders = [r for r in data.get("sales_daily", []) if shop and r["shop"] == shop["account"]]
    sessions = {r["day"]: r["sessions"] for r in data.get("sessions_daily", [])
                if ga and r["property_id"] == ga["account"] and measurement(r["sessions"])}
    series, values, complete = {}, {}, {}
    for field, key in (("orders", "purchases"), ("sales", "revenue"), ("visits", "sessions")):
        source = ga if field == "visits" else shop
        covered = bool(source and source["start_day"] <= days[0] <= days[-1] <= source["end_day"])
        if field == "visits":
            daily = [sessions.get(day) for day in days]
        else:
            observed = {}
            for row in orders:
                if days[0] <= row["day"] <= days[-1]:
                    d = row["day"]
                    if field == "sales" and row["currency"] != shop["currency"]:
                        observed[d] = None
                    elif measurement(row[key]) and observed.get(d, 0) is not None:
                        observed[d] = observed.get(d, 0) + row[key]
                    else:
                        observed[d] = None
            daily = [observed.get(d, 0 if shop and shop["start_day"] <= d <= shop["end_day"] else None)
                     for d in days]
            if field == "sales" and (not shop.get("currency") or None in observed.values()):
                daily = [None] * len(days)
        complete[field] = covered and None not in daily
        series[field] = daily
        # A subset of empty dates cannot establish zero for a longer selection.
        values[field] = fsum(v for v in daily if v is not None) if complete[field] or any(daily) else None
    return values, series, complete


def conversion(cur, org, shop, start, end, ranges):
    if not shop or "shopify_sessions" not in ranges:
        return None, None, "Shopify online store sessions missing."
    cur.execute("""select min(shop_opened) as opened,max(shop_opened) as latest_opened,
                   count(*) as days,sum(sessions) as visits,sum(completed) as converted,max(collected_at) as synced
                   from marketing_shopify_sessions_daily where organization_id=%s and shop=%s and timezone=%s
                   and day between %s and %s""", (org, shop["account"], shop["timezone"], start, end))
    r = cur.fetchone()
    if (not r["opened"] or r["opened"] != r["latest_opened"] or
            r["days"] != (end - max(start, r["opened"])).days + 1):
        return None, r["synced"], "Missing Shopify session dates."
    if not r["visits"]:
        return None, r["synced"], "No online store sessions."
    return float(r["converted"] / r["visits"]), r["synced"], ""


def organic(data, samples, ranges, latest, days):
    rows, statuses = [], []
    for source in ("facebook", "instagram"):
        label = source.title()
        posts = [r.get("samples", {}) for r in samples if r["source"] == source]
        view = "post_media_view" if source == "facebook" else "views"
        views = [p[view][0] for p in posts if view in p]
        paired = [p for p in posts if view in p and "total_interactions" in p and
                  p[view][1] == p["total_interactions"][1]]
        tagged = outcomes(data, label)["Tagged sessions"]
        first, last = ranges.get(source, (None, None))
        known = bool(first and first <= days[0] and last >= days[-1])
        count = len(posts) if posts or known else None
        fields = {"views": view, "interactions": "total_interactions", "link_clicks": "link_clicks",
                  "organic_views": FB_VIEW, "paid_views": "post_media_view_paid",
                  "reactions": "reactions", "likes": "likes", "comments": "comments",
                  "shares": "shares", "saves": "saved", "post_clicks": "post_clicks"}
        totals, coverage = {}, {}
        for name, key in fields.items():
            values = [p[key][0] for p in posts if key in p]
            totals[name] = sum(values) if values else None
            coverage[name] = len(values)
        unique = "post_total_media_view_unique" if source == "facebook" else "reach"
        viewers = [p[unique][0] for p in posts if unique in p]
        coverage["reach"] = len(viewers)
        coverage["engagement"] = len(paired)
        rows.append(dict(platform=label, posts=count, reach=viewers[0] if len(posts) == len(viewers) == 1 else None,
                         per_post_range=[min(viewers), max(viewers)] if viewers else None,
                         engagement=ratio(sum(p["total_interactions"][0] for p in paired),
                                          sum(p[view][0] for p in paired)),
                         visits=tagged, coverage=coverage, **totals))
        note = f"{len(views)}/{len(posts)} posts with verified views." if posts else "No stored posts in range."
        if not known:
            note += " Publication history may be partial."
        if source == "facebook" and coverage["organic_views"] < len(posts):
            note += " Combined totals shown. Organic view breakdown incomplete."
        if tagged is None:
            note += " No verified tagged visits."
        insight = latest.get(source + "_insights", {})
        if insight.get("status") in ("failed", "partial", "skipped"):
            note += " Insights sync " + insight["status"] + "."
        statuses.append(status(label + " Organic", source, ranges, latest, available=count is not None or tagged is not None,
                               complete=known and (source != "facebook" or coverage["organic_views"] == len(posts))
                               and len(views) == len(posts) and len(paired) == len(posts)
                               and tagged is not None and insight.get("status") == "succeeded", note=note))
    return rows, statuses


def build(start, end, lifetime, ranges, latest, data, accounts, samples, funnel):
    days = calendar(start, end)
    shop, ga = scope(data, "shopify_orders"), scope(data, "ga4_store")
    values, daily, complete = store(data, days)
    conversion_rate, collected, reason = funnel
    ad = paid.performance(accounts, days)
    organic_rows, organic_status = organic(data, samples, ranges, latest, days)
    order_complete = complete["orders"] and complete["sales"]
    statuses = [
        status("Shopify", "shopify_orders", ranges, latest, available=values["orders"] is not None,
               complete=order_complete, synced=shop.get("collected_at"), zone=shop.get("timezone"),
               note="" if order_complete else "Retained orders shown. Empty days outside import coverage are unknown."),
        status("Shopify sessions", "shopify_sessions", ranges, latest, available=collected is not None,
               complete=conversion_rate is not None, synced=collected, note=reason, zone=shop.get("timezone")),
        status("GA4", "ga4_store", ranges, latest, available=values["visits"] is not None,
               complete=complete["visits"], synced=ga.get("collected_at"), zone=ga.get("timezone"),
               note=f"{len(days)-daily['visits'].count(None)}/{len(days)} days with session rows."),
    ]
    for name, quality in ad["status"].items():
        sources = [a for a in accounts if a["platform"] == name]
        zones = sorted({a["zone"] for a in sources if a.get("zone")})
        statuses.append(status(name, name, ranges, latest, **quality, zone=", ".join(zones),
                               synced=next((a["synced"] for a in sources if a.get("synced")), None)))
    from backend.order_attribution import summarize
    attribution = summarize(data, shop, days, values)
    statuses.append(status("Shopify attribution", "shopify_attribution",
                           {**ranges, "shopify_attribution": ranges.get("shopify_orders", (None, None))}, latest,
                           available=values["orders"] is not None,
                           complete=attribution["identified"] == values["orders"],
                           note="Source coverage is measured across eligible store orders."))
    statuses.extend(organic_status)
    values.update(spend=ad["spend"], conversion=conversion_rate,
                  blended=ratio(ad["spend"], values["orders"]) if complete["orders"] and ad["complete"] else None)
    prior = {}
    if not lifetime:
        before, _, trusted = store(data, calendar(*previous_period(start, end)))
        for field in trusted:
            state = statuses[2 if field == "visits" else 0]
            if trusted[field] and complete[field] and not state["stale"]:
                prior[field] = before[field]
    last = shop.get("last_eligible_order")
    return dict(start=start, end=end, attribution=attribution, currency=shop.get("currency"), values=values, prior=prior, days=days,
                last=last if values["orders"] == 0 and last and last < start else None,
                daily={**daily, "spend": ad["series"]}, paid=ad["table"], organic=organic_rows, statuses=statuses)


def report(org, start, end, account_id=""):
    with database() as cur:
        cur.execute("set transaction isolation level repeatable read, read only")
        ranges = history(cur, org, account_id)
        lifetime = start is None
        if lifetime:
            start = min([end] + [first for first, _ in ranges.values()])
        data = commerce.summary(org, start, end, overview=True, cursor=cur,
                                daily_start=None if lifetime else previous_period(start, end)[0])
        samples = content_repository.social_coverage(org, start, end, cursor=cur, samples=True)
        funnel = conversion(cur, org, scope(data, "shopify_orders"), start, end, ranges)
        return build(start, end, lifetime, ranges, runs(cur, org, ranges, account_id), data, list(paid.accounts(cur, org, start, end, account_id)),
                     samples, funnel)


def demo_report(start, end):
    accounts = demo.accounts()
    lifetime = start is None
    start = start or min([end] + [a["synced_from"] for a in accounts])
    ads = [dict(platform=paid.GOOGLE, rows=[r for r in demo.snapshot(a["id"], start, end)["performance"]
                                          if r["kind"] == "campaigns"], first=a["synced_from"],
                last=a["synced_through"], zone=a["timezone"], currency=a["currency"]) for a in accounts]
    return build(start, end, lifetime, {}, {}, {}, ads, [], (None, None, "Demo workspace."))
