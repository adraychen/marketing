"""Tenant-scoped Meta paid import and reporting. Snapshot replacement is atomic."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import psycopg2
from backend import meta_accounts as policy
from psycopg2.extras import Json, execute_values

from backend.connectors.meta_ads import MetaAdsError, Reader, configuration, fetch
from backend.repositories import database
from backend.meta_platforms import fetch_platforms, reconcile

POLICY = ("Meta paid delivery across all placements in the selected advertising accounts, not Facebook-only placement data. "
          "Daily ad rows use account timezone, ad-set unified attribution, and action_report_time=impression. "
          "Website purchases use only offsite_conversion.fb_pixel_purchase. Missing action categories remain unavailable, "
          "not zero. Raw action categories overlap and must not be summed. Meta conversions are separate from Shopify "
          "orders and Google Ads conversions. Reach and frequency are daily per-ad observations and are never added. "
          "Budgets and bids are raw API minor currency units, not spend amounts, and reflect latest discovery. "
          "Creative data may be incomplete for existing-post, catalog, or dynamically generated ads.")


class SyncBusy(Exception):
    pass


def empty_report():
    return {"account":None, "campaigns":[], "adsets":[], "ads":[], "daily":[], "coverage":False,
            "stale":False, "policy":POLICY}


def status(org):
    config = configuration(org)
    with database() as cur:
        cur.execute("select account_id,data,synced_from,synced_through,synced_at from marketing_meta_ads_accounts where organization_id=%s order by synced_at desc", (org,))
        accounts = cur.fetchall()
        cur.execute("""select account_id,status,counts,message,finished_at from (
                       select *,row_number() over(partition by account_id order by finished_at desc) as position
                       from marketing_meta_ads_sync_runs where organization_id=%s and account_id=any(%s)
                       ) recent where position<=20 order by finished_at desc""", (org,list(policy.ACCOUNTS)))
        runs = cur.fetchall()
    accounts = [a for a in accounts if a["account_id"] in policy.ACCOUNTS]
    expiry = config["token_expires_at"] if config else None
    days = (datetime.fromisoformat(expiry)-datetime.now(timezone.utc)).total_seconds()/86400 if expiry else None
    return {"configured":bool(config), "account_ids":policy.ACCOUNTS, "account_id":config["account_id"] if config else None,
            "accounts":accounts, "runs":runs, "token_expires_at":expiry,
            "expiry_source":"Operator supplied; not verified by Meta" if expiry else "Unknown; check Meta Access Token Debugger",
            "token_expiring": days is not None and days<=7, "token_expired":days is not None and days<=0}


def record_failure(org, account_id, message):
    with database() as cur:
        cur.execute("insert into marketing_meta_ads_sync_runs(organization_id,account_id,status,message) values(%s,%s,'failed',%s)",
                    (org, account_id, message))


def write_import(cur, org, config, account, resources, metrics, first, end):
    account_id = config["account_id"]
    data = {**account, "api_version":config["version"], "token_expires_at":config["token_expires_at"],
            "expiry_source":"Operator supplied; not verified by Meta", "action_report_time":"impression",
            "use_unified_attribution_setting":True}
    cur.execute("""insert into marketing_meta_ads_accounts(organization_id,account_id,data,synced_from,synced_through)
                   values(%s,%s,%s,%s,%s) on conflict(organization_id,account_id) do update set
                   data=excluded.data,synced_from=excluded.synced_from,synced_through=excluded.synced_through,synced_at=now()""",
                (org,account_id,Json(data),first,end))
    # Retain older metadata. last_seen_at identifies resources absent from latest discovery.
    values = [(org,account_id,kind,row["id"],Json(row)) for kind,rows in resources.items() for row in rows]
    if values:
        execute_values(cur,"""insert into marketing_meta_ads_resources(organization_id,account_id,kind,resource_id,data)
                           values %s on conflict(organization_id,account_id,kind,resource_id) do update set
                           data=excluded.data,last_seen_at=now()""", values)
    cur.execute("delete from marketing_meta_ads_daily where organization_id=%s and account_id=%s and day between %s and %s",
                (org,account_id,first,end))
    if metrics:
        execute_values(cur,"insert into marketing_meta_ads_daily(organization_id,account_id,ad_id,day,campaign_id,adset_id,data) values %s",
                       [(org,account_id,row["ad_id"],row["day"],row["campaign_id"],row["adset_id"],Json(row)) for row in metrics])
    counts = {kind:len(rows) for kind,rows in resources.items()}
    counts.update(daily_ad_rows=len(metrics), review_count=len(account.get("review", {})),
                  start=str(first), end=str(end), placements=account.get("publisher_platform", {}).get("state"))
    state = "partial" if counts["placements"] == "unavailable" else "succeeded"
    cur.execute("insert into marketing_meta_ads_sync_runs(organization_id,account_id,status,counts) values(%s,%s,%s,%s)",
                (org,account_id,state,Json(counts)))
    return counts


def run_sync(org, days=90):
    config = configuration(org)
    if not config:
        raise MetaAdsError("Meta paid ads are not configured for this organization.")
    if not 1<=days<=365:
        raise MetaAdsError("Meta import lookback must be between 1 and 365 days.")
    if config["account_id"] != policy.PRIMARY:
        raise MetaAdsError("Expected the configured Okoo primary account.")
    results = {}
    for account_id in policy.ACCOUNTS:
        try:
            counts = sync_account(org, dict(config, account_id=account_id), days)
            results[account_id] = dict(status="succeeded", counts=counts)
        except SyncBusy:
            with database() as cur:
                cur.execute("""insert into marketing_meta_ads_sync_runs(organization_id,account_id,status,message)
                    values(%s,%s,'skipped','Account already synchronizing')""",(org,account_id))
            results[account_id] = dict(status="busy")
        except (MetaAdsError, psycopg2.Error) as exc:
            results[account_id] = dict(status="failed", message=str(exc) if isinstance(exc, MetaAdsError) else "Database unavailable")
    states = {r["status"] for r in results.values()}
    if states == {"busy"}:
        raise SyncBusy("Meta imports already running.")
    if "succeeded" not in states:
        raise MetaAdsError(" ".join(k+" "+v.get("message",v["status"]) for k,v in results.items()))
    return {"accounts": results, "partial": states != {"succeeded"} or any(
        r.get("counts", {}).get("placements") == "unavailable" for r in results.values())}


def retain_snapshot(cur, org, aid, first, end, daily, parts):
    """Reject silent truncation and preserve the exact pre-refresh delivery rows."""
    snapshot = {}
    for table, rows in (("marketing_meta_ads_daily", daily), ("marketing_meta_platform_daily", parts)):
        if rows is None:
            continue
        cur.execute(f"""select data from {table} where organization_id=%s and account_id=%s
                         and day between %s and %s order by day,ad_id""", (org,aid,first,end))
        old = [r["data"] for r in cur.fetchall()]
        def grain(r):
            return (r["ad_id"],r["day"],r.get("publisher_platform"))
        incoming = {grain(r):r.get("spend") for r in rows}
        if len(rows) != len(incoming) or any(grain(r) not in incoming or
                (r.get("spend") is not None and incoming[grain(r)] is None) for r in old):
            raise MetaAdsError("Incomplete Meta replacement. Retained prior reporting rows for review.")
        if old:
            snapshot[table] = old
    if snapshot:
        cur.execute("""insert into marketing_meta_spend_history(organization_id,account_id,observations)
                       values (%s,%s,%s)""", (org,aid,Json(snapshot)))


def sync_account(org, config, days):
    account_id = config["account_id"]
    if account_id not in policy.ACCOUNTS:
        raise MetaAdsError("Unauthorized Meta account.")
    try:
        with database() as cur:
            cur.execute("select pg_try_advisory_xact_lock(hashtextextended(%s,0)) as acquired", (f"meta-paid:{org}:{config['account_id']}",))
            if not cur.fetchone()["acquired"]:
                raise SyncBusy("A Meta paid-ads sync is already running.")
            cur.execute("select 1 from marketing_meta_ads_accounts limit 0")
            with httpx.Client(timeout=30,follow_redirects=False) as client:
                if config["token_expires_at"] and datetime.fromisoformat(config["token_expires_at"])<=datetime.now(timezone.utc):
                    raise MetaAdsError("The configured paid-ads token expiry is in the past. Renew it in Render.")
                identity = Reader(client,config).get(f"act_{config['account_id']}", {"fields":"account_id,timezone_name"})
                if str(identity.get("account_id")) != config["account_id"]:
                    raise MetaAdsError("Configured Meta ad account does not match the API response.")
                end = datetime.now(ZoneInfo(identity["timezone_name"])).date()-timedelta(days=1)
                first = end-timedelta(days=days-1)
                cur.execute("select to_regclass('public.marketing_meta_platform_daily') as present")
                platform_ready = bool(cur.fetchone().get("present"))
                cur.execute("select data from marketing_meta_ads_accounts where organization_id=%s and account_id=%s",
                            (org, config["account_id"]))
                previous = cur.fetchone() or {}
                if not previous and account_id == policy.SECONDARY:
                    # Cover launch even when the recurring refresh window is short.
                    first = min(first, policy.LAUNCH)
                account,resources,metrics = fetch(client,config,first,end)
                resources, metrics, pending = policy.restrict(account_id, resources, metrics)
                if account_id == policy.SECONDARY:
                    account["name"] = policy.LABELS[account_id]
                    account["review"] = pending
                    if account.get("currency") != "CAD" or account.get("timezone_name") not in ("America/Toronto","Canada/Eastern","America/New_York"):
                        raise MetaAdsError("Secondary account currency or timezone changed.")
                    if not resources["ads"] and not metrics:
                        raise MetaAdsError("No verified secondary advertisements visible. Retaining previous data.")
                platform_state = (previous.get("data") or {}).get("publisher_platform", {})
                platform_rows = None
                if platform_ready:
                    try:
                        platform_rows = fetch_platforms(client, config, first, end)
                        platform_rows = [r for r in platform_rows if policy.allowed(account_id, r)]
                        if any(i.get("metric") in (None,"spend") for i in reconcile(metrics, platform_rows)):
                            raise MetaAdsError("Platform breakdown disagrees with ad totals. Prior breakdown retained.")
                        platform_state = {"state": "available", "start": str(first), "end": str(end),
                                          "last_successful_sync": datetime.now(timezone.utc).isoformat(),
                                          "error": None, "reconciliation": reconcile(metrics, platform_rows)}
                    except (MetaAdsError, httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                        platform_rows = None
                        platform_state = {**platform_state, "state": "unavailable", "error":
                                          str(exc) if isinstance(exc, MetaAdsError) else "Platform request failed; prior data retained."}
                else:
                    platform_state = {"state": "unavailable", "error": "Apply the Meta platform delivery migration before syncing."}
                account["publisher_platform"] = platform_state
            retain_snapshot(cur, org, account_id, first, end, metrics, platform_rows)
            counts = write_import(cur,org,config,account,resources,metrics,first,end)
            if platform_rows is not None:
                cur.execute("delete from marketing_meta_platform_daily where organization_id=%s and account_id=%s and day between %s and %s",
                            (org, config["account_id"], first, end))
                if platform_rows:
                    execute_values(cur, "insert into marketing_meta_platform_daily(organization_id,account_id,ad_id,day,publisher_platform,data) values %s",
                                   [(org, config["account_id"], r["ad_id"], r["day"], r["publisher_platform"], Json(r)) for r in platform_rows])
            return counts
    except SyncBusy:
        raise
    except Exception as exc:
        # This transaction has rolled back. Never leak request details or block the next account.
        message = str(exc) if isinstance(exc,MetaAdsError) else "Meta paid-ads request or response failed. Previous import retained."
        record_failure(org,config["account_id"],message)
        raise MetaAdsError(message) from None


def report(org, start, end, account_id=""):
    wanted = policy.selected(account_id)
    config = configuration(org)
    # Legacy single-account configurations provide only account_id.
    if not account_id and config:
        wanted = config.get("account_ids", policy.ACCOUNTS if config["account_id"] == policy.PRIMARY else (config["account_id"],))
    result = dict(empty_report(), platform_daily=[], accounts=[], attribution_ads=[])
    with database() as cur:
        cur.execute("set transaction isolation level repeatable read, read only", ())
        cur.execute("select account_id,data,synced_from,synced_through,synced_at from marketing_meta_ads_accounts where organization_id=%s order by account_id", (org,))
        for account in cur.fetchall():
            aid = account["account_id"]
            if aid not in wanted and aid not in policy.ACCOUNTS:
                continue
            cur.execute("select kind,resource_id,data,last_seen_at from marketing_meta_ads_resources where organization_id=%s and account_id=%s order by kind,resource_id",(org,aid))
            for row in cur.fetchall():
                kind = row["kind"]
                item = dict(row["data"], account_id=aid, last_seen_at=row["last_seen_at"])
                if aid == policy.SECONDARY and not policy.allowed(aid, item, kind):
                    continue
                if kind == "ads":
                    result["attribution_ads"].append(item)
                if aid in wanted:
                    result[kind].append(item)
            if aid not in wanted:
                continue
            result["accounts"].append(account)
            info = account["data"]
            args = (org,aid,start,end)
            cur.execute("select data from marketing_meta_ads_daily where organization_id=%s and account_id=%s and day between %s and %s order by day,ad_id", args)
            result["daily"].extend(dict(r["data"], account_id=aid) for r in cur.fetchall() if aid != policy.SECONDARY or policy.allowed(aid,r["data"]))
            if info.get("publisher_platform", {}).get("last_successful_sync"):
                cur.execute("select data from marketing_meta_platform_daily where organization_id=%s and account_id=%s and day between %s and %s order by day,ad_id,publisher_platform", args)
                result["platform_daily"].extend(dict(r["data"], account_id=aid, currency=info.get("currency"),
                    timezone=info.get("timezone_name"), api_version=info.get("api_version"),
                    measurement_source="Meta Ads publisher_platform") for r in cur.fetchall() if aid != policy.SECONDARY or policy.allowed(aid,r["data"]))
    accounts = result["accounts"]
    if not accounts:
        return result
    missing = sorted(set(wanted) - {a["account_id"] for a in accounts})
    result["missing_accounts"] = missing
    first = max(a["synced_from"] for a in accounts)
    last = min(a["synced_through"] for a in accounts)
    stamp = min(a["synced_at"] for a in accounts)
    states = [a["data"].get("publisher_platform", {}) for a in accounts]
    available = not missing and all(s.get("state") == "available" for s in states)
    state = dict(state="available" if available else "unavailable",
                 start=max(s.get("start") or "" for s in states), end=min(s.get("end") or "" for s in states),
                 last_successful_sync=min((s["last_successful_sync"] for s in states if s.get("last_successful_sync")), default=None))
    result.update(coverage=not missing and first <= start <= end <= last,
                  stale=datetime.now(timezone.utc)-stamp > timedelta(hours=48),
                  platform_status=state, platform_coverage=available and bool(state["start"]) and state["start"]<=str(start)<=str(end)<=state["end"])
    result["account"] = accounts[0] if len(wanted)==1 else dict(account_id="all", synced_from=first,
        synced_through=last, synced_at=stamp, data=dict(name=policy.LABELS[""], currency="CAD",
        timezone_name="America/Toronto",publisher_platform=state))
    result["platform_reconciliation"] = reconcile(result["daily"], result["platform_daily"])
    # Insights can include inaccessible/deleted resources absent from metadata edges.
    for metric in result["daily"]:
        for kind,identifier,name in (("campaigns","campaign_id","campaign_name"),("adsets","adset_id","adset_name"),("ads","ad_id","ad_name")):
            if not any(row["id"]==metric[identifier] for row in result[kind]):
                data = {"account_id":metric["account_id"], "id":metric[identifier], "name":metric.get(name), "metadata_unavailable":True}
                if kind != "campaigns":
                    data["campaign_id"] = metric["campaign_id"]
                if kind == "ads":
                    data["adset_id"] = metric["adset_id"]
                result[kind].append(data)
    return result
