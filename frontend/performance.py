"""Decision tables with explicit denominators and comparable peer groups."""
from collections import defaultdict
from datetime import date
from statistics import median

import streamlit as st

from frontend.views import table
from backend.organic_scope import MEDIA, POLICY_VERSION
from backend.meta_purchase_metrics import purchase_totals


def divide(a, b, factor=1):
    return a * factor / b if a is not None and b else None


def complete(rows, key):
    values = [row.get(key) for row in rows]
    return sum(values) if values and None not in values else None


def paid_rows(data, level, currency):
    groups = defaultdict(list)
    objectives = {c["id"]: c.get("objective") for c in data.get("campaigns", [])}
    ads = {a["id"]: a for a in data.get("ads", [])}
    for r in data["daily"]:
        groups[r["campaign_id"], r.get(level + "_id")].append(r)
    output = []
    for (campaign, identifier), rows in groups.items():
        r = rows[0]
        spend, impressions, clicks, links, visits, sales, value = [
            complete(rows, k) for k in ("spend", "impressions", "clicks", "inline_link_clicks",
                                        "landing_page_views", "website_purchases", "website_purchase_value")]
        purchases = purchase_totals(rows, spend, data.get("coverage", False))
        sale_total = purchases["website_purchases_status"] == "Reported total"
        value_total = purchases["website_purchase_value_status"] == "Reported total"
        creative = ads.get(identifier, {}).get("creative") if level == "ad" else None
        creative = creative if isinstance(creative, dict) else {}
        settings = {x.get("attribution_setting") for x in rows}
        attribution = next(iter(settings)) if len(settings) == 1 else None
        output.append({"Item": r.get(level + "_name") or identifier, "Objective": objectives.get(campaign),
                       "Spend": spend, "Purchases": purchases["website_purchases"],
                       "Purchase coverage": purchases["website_purchases_status"],
                       "Value coverage": purchases["website_purchase_value_status"],
                       "CPA": divide(spend, sales) if sale_total else None,
                       "ROAS": divide(value, spend) if value_total else None,
                       "Revenue": purchases["website_purchase_value"], "Impressions": impressions, "CPM": divide(spend, impressions, 1000),
                       "Clicks": clicks, "CTR %": divide(clicks, impressions, 100), "CPC": divide(spend, clicks),
                       "Link clicks": links, "Link CTR %": divide(links, impressions, 100),
                       "Cost per link click": divide(spend, links), "Landing page views": visits,
                       "Visits / link clicks %": divide(visits, links, 100),
                       "Purchases / visits %": divide(sales, visits, 100) if sale_total else None,
                       "Days reported": len({x["day"] for x in rows}), "Currency": currency,
                       "Attribution": attribution, "Campaign": r.get("campaign_name"), "Ad set": r.get("adset_name") if level != "campaign" else None,
                       "Headline": creative.get("title"), "Copy": creative.get("body"),
                       "CTA": creative.get("call_to_action_type"), "Campaign ID": campaign, "Item ID": identifier})
    return output


def review(rows, metric, group, experiment, lower=False):
    peers = defaultdict(list)
    for r in rows:
        if r.get(metric) is not None and None not in group(r):
            peers[group(r)].append(r[metric])
    result = []
    for r in rows:
        values = peers[group(r)]
        score = r.get(metric)
        baseline = median(values) if len(values) >= 3 and score is not None else None
        action = "Insufficient comparable data"
        if baseline is not None:
            action = "At median" if score == baseline else (
                "Retest with a similar audience" if (score < baseline) == lower else experiment)
        result.append({"Item": r.get("Item") or r.get("Content"), metric: score, "Group median": baseline,
                       "Measured items": len(values), "Next test": action, **r})
    return sorted(result, key=lambda r: (r[metric] is None, (1 if lower else -1)*(r[metric] or 0)))


def social(base, placement, data, previous, start, end, currency, selected):
    from frontend.meta_ads import platform_scope
    from frontend.meta_daily_charts import show_daily_charts
    now, prior = [platform_scope(d, placement) for d in (data, previous)]
    st.caption(f"{placement.title()} placements · {currency} · {start} to {end}")
    if not now["coverage"] or now["stale"]:
        st.warning("Partial or stale delivery. Check Connections & Sync before changing budgets.")
    if not now["daily"]:
        st.info("No imported delivery for these campaigns and dates.")
    else:
        level = {"Ads": "ad", "Ad sets": "adset", "Campaigns": "campaign"}[
            st.radio("Compare", ["Ads", "Ad sets", "Campaigns"], horizontal=True)]
        goals = {"Sales": ("ROAS", "Test the offer and checkout", False),
                 "Acquisition": ("CPA", "Test audience targeting", True),
                 "Traffic": ("Cost per link click", "Test the headline and call to action", True),
                 "Awareness": ("CPM", "Test a broader audience", True)}
        goal = st.radio("Evaluate for", list(goals), horizontal=True)
        metric, test, lower = goals[goal]
        rows = paid_rows(now, level, currency)
        old = {(r["Campaign ID"], r["Item ID"]): r for r in paid_rows(prior, level, currency)}
        for row in rows:
            if now["coverage"] and prior["coverage"]:
                row["Previous " + metric] = old.get((row["Campaign ID"], row["Item ID"]), {}).get(metric)
        st.caption("Median requires three measured items with the same campaign objective. Check spend, days and purchase counts before scaling. Reported subtotals show known purchases. Related rates require complete reporting.")
        def peer_group(r):
            if not now["coverage"] or now["stale"]:
                return (None,)
            return (r["Objective"], r["Attribution"]) if goal in ("Sales", "Acquisition") else (r["Objective"],)
        table(review(rows, metric, peer_group, test, lower),
              download_name=f"paid-{placement}-{level}-{goal}-{start}-{end}.csv")
        with st.expander("Daily trends"):
            show_daily_charts(now, start, end, currency)
    if placement == "instagram" and st.checkbox("Show Instagram campaign matches"):
        from frontend.instagram_report import campaigns
        campaigns(base + "/content", start, end, selected)


def enrich(row, end):
    if row.get("Performance scope") != "Organic only" or row.get("Reporting policy") != POLICY_VERSION:
        raise ValueError("Content comparisons require scope-filtered organic rows.")
    r = dict(row)
    try:
        observed = date.fromisoformat(str(r.get("Observed at (UTC)") or end)[:10])
        age = (observed - date.fromisoformat(str(r["Publication date (UTC)"])[:10])).days
        r["Age in days"] = age if age >= 0 else None
    except (ValueError, TypeError):
        r["Age in days"] = None
    for field in ("Total engagements", "Comments", "Likes / Reactions"):
        aligned = r.get(field + " observed (UTC)") == r.get(MEDIA + " observed (UTC)")
        r[field + " per 1,000 views"] = divide(r.get(field), r.get(MEDIA), 1000) if aligned else None
    r["Purchases / sessions %"] = divide(r.get("Conversions"), r.get("Website sessions"), 100)
    return r


def cohort(r):
    age = r["Age in days"]
    return (r["Platform"], r["Content type"], r["Performance basis"],
            None if age is None else "0–2" if age < 3 else "3–6" if age < 7 else "7–29" if age < 30 else "30+")
