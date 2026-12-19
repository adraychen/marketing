from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from backend.metrics import previous_period, ratio
from backend.meta_purchase_metrics import PURCHASE_NOTE, purchase_totals
from frontend.client import APIError, call
from frontend.views import number, table
from backend.meta_platforms import NOTE as PLATFORM_NOTE, METRICS as PLATFORM_METRICS, reconcile


def load_report(base,start,end,account_id=""):
    return call(f"{base}/meta-ads/report",params={"start":str(start),"end":str(end),"account_id":account_id})


def campaign_option_label(row):
    return f"{row.get('name') or row['id']} · {row.get('effective_status') or row.get('status') or 'Unknown status'} · {row['id']}"


def active_campaigns(data):
    return [row for row in data['campaigns']
            if (row.get('effective_status') or row.get('status')) == 'ACTIVE']


def scoped(data, campaign_ids):
    ids = set(campaign_ids)
    daily = [row for row in data["daily"] if row["campaign_id"] in ids]
    platforms = [row for row in data.get("platform_daily", []) if row["campaign_id"] in ids]
    return {**data, "platform_daily": platforms, "platform_reconciliation": reconcile(daily, platforms),
            "campaigns":[row for row in data["campaigns"] if row["id"] in ids],
            "adsets":[row for row in data["adsets"] if row.get("campaign_id") in ids],
            "ads":[row for row in data["ads"] if row.get("campaign_id") in ids],
            "daily":[row for row in data["daily"] if row["campaign_id"] in ids]}


def platform_coverage(data):
    state = data.get("platform_status", {})
    return [{"channel": "Meta Paid — " + platform.title(), "data_source": "Meta Ads publisher_platform",
             "state": state.get("state", "unavailable") if data.get("account") else "disconnected",
             "complete_date_coverage": data.get("platform_coverage", False), "last_successful_sync": state.get("last_successful_sync"),
             "available_metrics": [key for key in (*PLATFORM_METRICS, "reach") if any(r.get(key) is not None for r in data.get("platform_daily", []) if r["publisher_platform"] == platform)],
             "unavailable_metrics": [key for key in (*PLATFORM_METRICS, "reach") if not any(r.get(key) is not None for r in data.get("platform_daily", []) if r["publisher_platform"] == platform)],
             "attribution_limitations": PLATFORM_NOTE, "tracking_or_permission_errors": state.get("error")}
            for platform in ("facebook", "instagram")]


def totals(data):
    rows = data["daily"]
    result = {}
    for key in ("spend","impressions","clicks","inline_link_clicks"):
        values = [row.get(key) for row in rows]
        result[key] = (sum(values) if values and all(value is not None for value in values)
                       else 0 if not rows and data["coverage"] else None)
    result["ctr"] = ratio(result["clicks"],result["impressions"])
    result["cpc"] = ratio(result["spend"],result["clicks"])
    result.update(purchase_totals(rows, result['spend'], data['coverage']))
    return result


def campaigns(data):
    grouped = defaultdict(list)
    for row in data["daily"]:
        grouped[row["campaign_id"]].append(row)
    return [{"account_id":row.get("account_id"),"campaign_id":row["id"],"campaign":row.get("name"),"status":row.get("effective_status"),
             **totals({**data,"daily":grouped[row["id"]]})} for row in data["campaigns"]]


def platform_scope(data, platform):
    if platform is None:
        return data
    state = data.get('platform_status', {})
    return {**data, 'daily': [r for r in data.get('platform_daily', []) if r['publisher_platform'] == platform],
            'coverage': bool(data.get('platform_coverage')),
            'stale': data.get('stale', False) or state.get('state') != 'available'}


def platform_summary(data):
    labels = {'facebook': 'Facebook Ads', 'instagram': 'Instagram Ads'}
    platforms = list(labels) + sorted({r['publisher_platform'] for r in data.get('platform_daily', [])} - labels.keys())
    account = data.get('account') or {}
    result = []
    for platform in platforms:
        scoped_data = platform_scope(data, platform)
        values = totals(scoped_data)
        result.append({'Platform': labels.get(platform, 'Meta · ' + platform.replace('_', ' ').title()),
                       'Account': account.get('data', {}).get('name'),
                       'Currency': account.get('data', {}).get('currency'),
                       'Status': ('Breakdown unavailable — sync Meta Paid Ads' if not data.get('platform_status', {}).get('last_successful_sync')
                                  else 'Stale import' if scoped_data['stale'] else 'Imported' if scoped_data['coverage'] else 'Partial coverage'),
                       'Spend': values['spend'], 'Impressions': values['impressions'], 'Clicks': values['clicks'],
                       'Link clicks': values['inline_link_clicks'],
                       'Link CTR': ratio(values['inline_link_clicks'], values['impressions']),
                       'Cost per link click': ratio(values['spend'], values['inline_link_clicks']),
                       'Meta website purchases': values['website_purchases'],
                       'CTR': values['ctr'], 'Avg. CPC': values['cpc'],
                       'Purchase coverage': values['website_purchases_status'],
                       'Value coverage': values['website_purchase_value_status'],
                       'Purchase value': values['website_purchase_value'], 'ROAS': values['website_roas']})
    return result


def add_meta_report(report,base,start,end,campaign_ids,data=None,include_ai=False):
    data = scoped(data or load_report(base,start,end),campaign_ids)
    account = data["account"]
    report.note(data["policy"])
    report.note(PURCHASE_NOTE)
    report.table("Meta paid coverage", [{"account_id":account["account_id"] if account else None,
        "start":str(start),"end":str(end),"complete":data["coverage"],"stale":data["stale"],
        "synced_from":account["synced_from"] if account else None,
        "synced_through":account["synced_through"] if account else None,
        "metadata":account["data"] if account else None}])
    if not data["coverage"]:
        report.note("Meta paid import does not fully cover these dates. Reported rows are partial, not complete totals.")
    if data["stale"]:
        report.note("Meta paid import is over 48 hours old.")
    if data.get("accounts"):
        report.table("Meta account coverage", [dict(account_id=a["account_id"], start=a["synced_from"],
                      end=a["synced_through"], refreshed=a["synced_at"]) for a in data["accounts"]])
    report.table("Meta paid overview",[totals(data)])
    from frontend.reports import paid_dashboard_row
    report.table("Meta Ads dashboard metrics", [{**paid_dashboard_row("Meta Ads", totals(data), "website_purchases",
        account["data"].get("currency") if account else None),
        "Data status": "Needs refresh" if data["stale"] else "Available" if data["coverage"] else "Partial period"}])
    report.table("Meta paid campaign performance",campaigns(data))
    report.table("Meta paid campaign settings",data["campaigns"])
    report.table("Meta paid ad set settings and targeting",data["adsets"])
    report.table("Meta paid ads and creative",data["ads"])
    report.table("Meta paid daily ad performance",data["daily"])
    report.note(PLATFORM_NOTE)
    report.table("Meta publisher-platform channel coverage", platform_coverage(data))
    report.table("Meta Facebook and Instagram summary", platform_summary(data))
    report.table("Meta publisher-platform daily ad performance", data.get("platform_daily", []))
    report.table("Meta publisher-platform reconciliation", data.get("platform_reconciliation", []))
    from frontend.campaign_evaluation import add_report, load
    try:
        add_report(report, load(base, start, end), campaign_ids, base, include_ai)
    except APIError as exc:
        report.note('Campaign evaluation unavailable: ' + str(exc))


def sync_panel(base,mode,role):
    status = call(f"{base}/meta-ads/status")
    if not status["configured"]:
        st.info("Meta paid ads are not connected. Add the paid-ads settings to Render, separate from the organic Page token.")
    else:
        st.write(f"Configured paid ad account: {status['account_id']}")
        st.caption("Configuration is present. A successful sync verifies access.")
    if status.get("schema_ready") is False:
        st.warning("Apply the Meta paid-ads migration before importing.")
    st.write("Token expiry: " + (status.get("token_expires_at") or "Unknown"))
    st.caption(status.get("expiry_source", ""))
    if status.get("token_expiring"):
        st.warning("The configured token expiry is within seven days or has passed. Renew it in Render.")
    if mode == "live" and role == "admin" and status["configured"]:
        if st.button("Sync Meta paid ads",type="primary",disabled=status.get("schema_ready") is False):
            try:
                with st.spinner("Importing Meta paid performance..."):
                    result = call(f"{base}/meta-ads/sync","POST",timeout=600)
                counts = result["counts"]
                if counts.get("partial"):
                    st.warning("Some accounts did not refresh. Check sync history.")
                else:
                    st.success("Meta paid synchronization completed.")
                table([dict(account_id=k, **v) for k,v in counts.get("accounts", {}).items()])
                status = call(f"{base}/meta-ads/status")
            except APIError as exc:
                st.error(str(exc))
    st.caption("Imports campaigns, ad sets, ads/creative, and daily paid delivery/actions. "
               "Existing-post or dynamic creative may expose only partial text. Reach is not added across ads or dates.")
    table(status["accounts"])
    with st.expander("Paid sync history",expanded=True):
        table(status["runs"])
    return status


def show_meta_ads(base, mode, placement=None):
    from frontend.meta_performance import show
    show(base, mode, placement)
