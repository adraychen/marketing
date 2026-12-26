"""Exact account Insights. Never sum reach across accounts, dates or placements."""
import json
import httpx
import psycopg2
from psycopg2.extras import Json
from backend import meta_accounts as policy
from backend.connectors.meta_ads import configuration, Reader, MetaAdsError, action_value
from backend.metrics import ratio
from backend.repositories import database


def fetch(reader, aid, start, end, ids, split):
    if aid not in policy.ACCOUNTS or (aid == policy.SECONDARY and
            (not ids or not set(ids).issubset(policy.APPROVED))):
        raise ValueError("Unsupported reporting scope")
    params = dict(level="account", fields="account_id,date_start,date_stop,impressions,reach",
                  time_range=json.dumps(dict(since=str(start), until=str(end))))
    if ids:
        params["filtering"] = json.dumps([dict(field="ad.id", operator="IN", value=ids)])
    if split:
        params["breakdowns"] = "publisher_platform"
    result = {}
    path = "act_"+aid+"/insights"
    # Reuse the exact account/date/ad scope. Keep the original request available
    # if a placement or API version cannot return the optional purchase fields.
    try:
        rows = list(reader.rows(path, dict(params, fields=params["fields"]+",spend,actions,action_values",
                                           use_unified_attribution_setting="true",action_report_time="impression")))
    except MetaAdsError:
        rows = reader.rows(path, params)
    for row in rows:
        key = row["publisher_platform"] if split else ""
        if (row["account_id"] != aid or row["date_start"] != str(start)
                or row["date_stop"] != str(end) or key in result
                or not str(row["reach"]).isdigit() or not str(row["impressions"]).isdigit()):
            raise ValueError("Unexpected Insights response")
        result[key] = row
    return result


WHERE = """where organization_id=%s and account_id=%s and start_day=%s and end_day=%s
           and ad_ids=%s::text[] and by_platform=%s"""


def lookup(org, aid, start, end, ids, split):
    if len(ids)>80:
        return {}
    args = (org, aid, start, end, ids, split)
    try:
        with database() as cur:
            cur.execute("""insert into marketing_meta_reach
                (organization_id,account_id,start_day,end_day,ad_ids,by_platform)
                values (%s,%s,%s,%s,%s,%s) on conflict do nothing""", args)
            cur.execute("""select observations, fetched_at > now() -
                case when observations is null then interval '10 minutes' else interval '12 hours' end as fresh
                from marketing_meta_reach """+WHERE+" for update skip locked", args)
            cached = cur.fetchone()
            if not cached or cached["fresh"]:
                return (cached or {}).get("observations") or {}
            config = configuration(org)
            if not config:
                return {}
            try:
                with httpx.Client(timeout=6, follow_redirects=False) as client:
                    data = fetch(Reader(client, config),aid,start,end,ids,split)
            except (MetaAdsError,httpx.HTTPError,KeyError,ValueError,TypeError):
                data = None
            cur.execute("update marketing_meta_reach set fetched_at=clock_timestamp(),observations=%s "+WHERE,
                        (Json(data) if data is not None else None,*args))
            return data or {}
    except (psycopg2.Error,MetaAdsError):
        return {}


def pending(org):
    """Serve a bounded queue when only the worker has reporting credentials."""
    if not org or not configuration(org):
        return
    with database() as cur:
        cur.execute("""select * from marketing_meta_reach where organization_id=%s
            and fetched_at is null order by requested_at limit 16""", (org,))
        jobs = cur.fetchall()
    for j in jobs:
        lookup(org,j["account_id"],j["start_day"],j["end_day"],j["ad_ids"],j["by_platform"])


def verify_purchases(record, row):
    """Confirm sparse ad-day subtotals against a single matching Insights observation."""
    from backend.meta_performance import change
    sample = record["current"]
    v = sample["values"]
    if (not sample["complete"] or len(sample["settings"]) != 1 or "Unknown" in sample["settings"]
            or "spend" in sample["partial"] or "impressions" in sample["partial"]
            or v["impressions"] != int(row["impressions"])):
        return
    try:
        if float(row["spend"]) != v["spend"]:
            return
        for field, key in (("actions","website_purchases"),("action_values","website_purchase_value")):
            amount = action_value(row.get(field), "offsite_conversion.fb_pixel_purchase")
            if amount is None or (v[key] is not None and abs(amount-v[key]) > 0.000001):
                continue
            v[key] = amount
            if key in sample["partial"]:
                sample["partial"].remove(key)
            sample.setdefault("period_verified", []).append(key)
            if field == "actions":
                v["meta_cpa"] = ratio(v["spend"],amount)
            else:
                v["meta_roas"] = ratio(amount,v["spend"])
            record["absolute"], record["percent"] = change(sample,record["previous"])
    except (KeyError,ValueError,TypeError,MetaAdsError):
        return


def attach(result, org, filters):
    levels = result["levels"]
    scope = result["scope"]
    selected = policy.selected(filters.account_id)
    platform = filters.platform
    filtered = filters.ads or filters.adsets or filters.campaigns or filters.kind
    for record in levels["Accounts"]:
        aid = record["id"]
        sample = record["current"]
        impressions = sample["values"]["impressions"]
        if (aid not in selected or not sample["complete"] or not impressions
                or "impressions" in sample["partial"]):
            continue
        ids = sorted({r["ad_id"] for r in result["delivery"] if r["account_id"]==aid})
        if not filtered:
            ids = sorted(policy.APPROVED) if aid == policy.SECONDARY else []
        elif not ids:
            continue
        row = lookup(org,aid,scope["start"],scope["end"],ids,bool(platform)).get(platform)
        if not row or int(row["impressions"]) != impressions or int(row["reach"]) <= 0:
            continue
        verify_purchases(record,row)
        if all(r["account_id"] == aid for r in result["delivery"]):
            verify_purchases(levels["Total"][0],row)
            for name in ("Campaigns","Ad sets","Ads and creative"):
                for group in levels[name]:
                    if group["current"]["rows"] == sample["rows"]:
                        verify_purchases(group,row)
        targets = [sample]
        if len(selected)==1:
            targets.append(levels["Total"][0]["current"])
            if platform:
                targets.extend(r["current"] for r in levels["Platforms"] if r["id"]==platform)
            if scope["start"] == scope["end"]:
                targets.extend(r["current"] for r in levels["Daily"] if r["id"]==scope["start"])
        for target in targets:
            if target["values"]["impressions"] == impressions:
                target["values"].update(reach=int(row["reach"]),frequency=impressions/int(row["reach"]))
                target["reported"].update(reach=1,frequency=1)
