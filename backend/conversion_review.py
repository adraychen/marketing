"""Opt-in read-only provider checks attached to a completed account audit."""
from datetime import timedelta
import json

import httpx
from psycopg2.extras import Json

from backend import meta_accounts as policy
from backend.connectors.meta_ads import Reader, configuration, insight_params
from backend.repositories import database


def insights(reader, aid, start, end, timing="impression", daily=True, extra=""):
    params = insight_params(start, end)
    params.update(action_report_time=timing,
                  fields="ad_id,adset_id,campaign_id,date_start,date_stop,account_currency,attribution_setting,actions,action_values"+extra)
    if not daily:
        params.pop("time_increment")
    if aid == policy.SECONDARY:
        params["filtering"] = json.dumps([dict(field="ad.id", operator="IN", value=sorted(policy.APPROVED))])
    found = []
    count = 0
    for row in reader.rows(f"act_{aid}/insights", params):
        if not policy.allowed(aid, row):
            continue
        count += 1
        measures = {}
        for key in ("actions","action_values","conversions","conversion_values","purchase_roas","website_purchase_roas"):
            items = [(a["action_type"],a.get("value")) for a in row.get(key) or []
                     if any(s in a["action_type"] for s in ("purchase","checkout","add_to_cart"))]
            if items:
                measures[key] = items
        if measures:
            found.append({**{k:v for k,v in row.items() if not isinstance(v,(list,dict))}, **measures})
    return dict(rows=count, results=found)


def ga_check(client, cur, org, day):
    from backend.commerce import google_headers, analytics_response
    cur.execute("""select account from marketing_commerce_coverage where organization_id=%s
                   and source='ga4_store' and %s between start_day and end_day""",(org,day))
    prop = cur.fetchone()["account"]
    if not str(prop).isdigit():
        raise ValueError()
    cur.execute("""select order_id from marketing_shopify_orders where organization_id=%s and eligible
                   and (created_at at time zone 'America/Toronto')::date=%s""",(org,day))
    orders = {str(r["order_id"]).split("/")[-1] for r in cur.fetchall()}
    endpoint = f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runReport"
    body = analytics_response(client.post(endpoint,headers=google_headers(endpoint,"analytics.readonly"),json={
        "dateRanges":[{"startDate":day,"endDate":day}],
        "dimensions":[{"name":k} for k in ("transactionId","sessionSource","sessionMedium","sessionCampaignName","landingPage")],
        "metrics":[{"name":k} for k in ("eventCount","ecommercePurchases","purchaseRevenue")],
        "dimensionFilter":{"filter":{"fieldName":"eventName","stringFilter":{"matchType":"EXACT","value":"purchase"}}}}))
    checks = []
    for row in body.get("rows",[]):
        tx, source, medium, campaign, landing = [d["value"] for d in row["dimensionValues"]]
        checks.append(dict(match=tx in orders, tagged=(source,medium,campaign)==("facebook","paid_social","okoo_promaster_10day"),
                           product=landing=="/products/citizen-promaster-dive-eco-drive-watch-44mm",
                           metrics=[m["value"] for m in row["metricValues"]]))
    return dict(currency=body.get("metadata",{}).get("currencyCode"),checks=checks)


def requested(org):
    cfg = configuration(org) if org else None
    if not cfg:
        return
    for aid in policy.ACCOUNTS:
        with database() as cur:
            cur.execute("""select through_day from marketing_meta_spend_audits
               where organization_id=%s and account_id=%s and finished_at is not null
               and result->'conversion_review'->>'state'='requested' limit 1 for update skip locked""",(org,aid))
            record = cur.fetchone()
            if not record:
                continue
            end = record["through_day"]
            start = end-timedelta(days=89)
            result = dict(state="finished",version=cfg["version"])
            with httpx.Client(timeout=25,follow_redirects=False) as client:
                reader = Reader(client,dict(cfg,account_id=aid))
                for key, options in [("daily",{}),("conversion",dict(timing="conversion")),
                                     ("period",dict(daily=False,extra=",purchase_roas,website_purchase_roas")),
                                     ("other",dict(extra=",conversions,conversion_values"))]:
                    try:
                        result[key] = insights(reader,aid,start,end,**options)
                    except Exception as exc:
                        result[key] = type(exc).__name__
                if aid == policy.PRIMARY:
                    try:
                        pixel = reader.get("1145795181312946",{"fields":"id,is_unavailable,last_fired_time"})
                        result["pixel"] = {k:pixel.get(k) for k in ("id","is_unavailable","last_fired_time")}
                    except Exception as exc:
                        result["pixel"] = type(exc).__name__
                    try:
                        result["ga"] = ga_check(client,cur,org,"2026-11-14")
                    except Exception as exc:
                        result["ga"] = type(exc).__name__
            cur.execute("""update marketing_meta_spend_audits set result=jsonb_set(result,'{conversion_review}',%s)
                         where organization_id=%s and account_id=%s and through_day=%s""",(Json(result),org,aid,end))
