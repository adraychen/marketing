"""Explicit, one-shot reporting requests. No Meta writes or credential exports."""
from datetime import date, timedelta
from decimal import Decimal
import json
import time

import httpx
from psycopg2.extras import Json

from backend import meta_accounts as policy
from backend.connectors.meta_ads import Reader, configuration, MetaAdsError
from backend.repositories import database


def collect(client, config, end):
    aid = config["account_id"]
    if aid not in policy.ACCOUNTS:
        raise ValueError("Account not approved")
    reader = Reader(client, config)
    path = "act_" + aid
    identity = reader.get(path, {"fields":"account_id,currency,timezone_name"})
    if identity["account_id"] != aid or identity["currency"] != "CAD":
        raise ValueError("Account mismatch")
    out = dict(account=aid, currency=identity["currency"], zone=identity["timezone_name"],
               version=config["version"], through=str(end), errors={})
    fields = "account_id,account_name,account_currency,date_start,date_stop,spend,impressions,clicks,inline_link_clicks"
    start = end - timedelta(days=89)

    def read(key, level, extra="", daily=False, split="", maximum=False):
        params = {"level":level, "fields":fields+extra}
        if maximum:
            params["date_preset"] = "maximum"
        else:
            params["time_range"] = json.dumps(dict(since=str(start), until=str(end)))
        if daily:
            params["time_increment"] = "1"
        if split:
            params["breakdowns"] = split
        for trial in range(3):
            try:
                rows = list(reader.rows(path+"/insights",params))
                selected = []
                seen = set()
                for row in rows:
                    left, right = map(date.fromisoformat,(row["date_start"],row["date_stop"]))
                    if row["account_id"] != aid or row["account_currency"] != "CAD":
                        raise ValueError("Invalid scope")
                    if daily and left != right or not maximum and not start <= left <= right <= end:
                        raise ValueError("Invalid dates")
                    spend = Decimal(row["spend"])
                    if not spend.is_finite() or spend < 0:
                        raise ValueError("Invalid amount")
                    if level != "account":
                        kind = {"ad":"ads","campaign":"campaigns","adset":"adsets"}[level]
                        if not policy.allowed(aid, dict(row,id=row[level+"_id"]),kind):
                            out["excluded_"+key] = out.get("excluded_"+key,0)+1
                            continue
                    grain = (left,right,row.get(level+"_id"),row.get("publisher_platform"),row.get("platform_position"))
                    if grain in seen:
                        raise ValueError("Duplicate observation")
                    seen.add(grain)
                    selected.append({k:v for k,v in row.items() if k != "account_name"})
                out[key] = selected
                return
            except Exception as exc:
                if trial < 2 and (isinstance(exc,httpx.TransportError) or "rate limit" in str(exc)):
                    time.sleep(4 * (trial+1))
                    continue
                out["errors"][key] = str(exc) if isinstance(exc,MetaAdsError) else type(exc).__name__
                return

    campaign = ",campaign_id,campaign_name"
    adset = campaign + ",adset_id,adset_name"
    ad = adset + ",ad_id,ad_name"
    read("control","account")
    read("account_daily","account",daily=True)
    read("maximum","account",maximum=True)
    read("maximum_daily","account",daily=True,maximum=True)
    read("campaigns","campaign",campaign)
    read("adsets","adset",adset)
    read("ads","ad",ad)
    read("daily","ad",ad,True)
    read("publisher","ad",ad,True,"publisher_platform")
    read("placements","ad",ad,True,"publisher_platform,platform_position")
    read("historical_ads","ad",ad,True,maximum=True)
    out["promotion"] = []
    for r in out.get("ads",[]):
        try:
            obj = reader.get(r["ad_id"], {"fields":"id,source_ad_id,campaign{id,boosted_object_id},creative{object_story_id,effective_object_story_id,source_instagram_media_id,effective_instagram_media_id}"})
            out["promotion"].append({k:obj[k] for k in ("id","source_ad_id","campaign","creative") if k in obj})
        except MetaAdsError:
            out["errors"]["metadata_"+r["ad_id"]] = "Optional metadata unavailable"
    return out


def repeat(org, config, result, end):
    """Run the ordinary importer twice only after independent spend controls agree."""
    from backend.meta_ads import sync_account
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if end != datetime.now(ZoneInfo(result["zone"])).date() - timedelta(days=1):
        return "Outside requested completed day"
    if any(k.startswith("excluded_") for k in result):
        return "Review excluded delivery"
    control = result.get("control") or []
    if len(control) != 1:
        return "Missing account control"
    expected = Decimal(control[0]["spend"])
    for key in ("account_daily","campaigns","adsets","ads","daily","publisher"):
        if key not in result or sum(Decimal(r["spend"]) for r in result[key]) != expected:
            return "Review " + key
    checks = []
    for _ in range(2):
        counts = sync_account(org,config,90)
        with database() as cur:
            cur.execute("""select count(*) as rows,count(distinct (ad_id,day)) as distinct_rows,
                sum((data->>'spend')::numeric)::text as spend from marketing_meta_ads_daily
                where organization_id=%s and account_id=%s and day between %s and %s""",
                        (org,config["account_id"],end-timedelta(days=89),end))
            saved = dict(cur.fetchone())
        checks.append(dict(saved,placements=counts["placements"]))
        if Decimal(saved["spend"]) != expected or saved["rows"] != saved["distinct_rows"]:
            break
    return checks


def requested(org):
    if not org:
        return
    config = configuration(org)
    if not config:
        return
    for aid in policy.ACCOUNTS:
        with database() as cur:
            cur.execute("""select through_day from marketing_meta_spend_audits
                where organization_id=%s and account_id=%s and finished_at is null
                order by requested_at limit 1 for update skip locked""", (org,aid))
            row = cur.fetchone()
            if not row:
                continue
            end = row["through_day"]
            try:
                with httpx.Client(timeout=35,follow_redirects=False) as client:
                    result = collect(client,dict(config,account_id=aid),end)
            except Exception as exc:
                result = {"errors":{"request":type(exc).__name__}}
            if "zone" in result:
                try:
                    result["repeat"] = repeat(org,dict(config,account_id=aid),result,end)
                except Exception as exc:
                    result["repeat"] = type(exc).__name__
            cur.execute("""update marketing_meta_spend_audits set finished_at=clock_timestamp(),result=%s
                 where organization_id=%s and account_id=%s and through_day=%s""",
                        (Json(result),org,aid,end))
