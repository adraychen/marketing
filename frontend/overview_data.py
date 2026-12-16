"""A deliberately small business projection. Detailed report schemas stay independent."""
from collections import defaultdict
from datetime import date
from math import fsum

from backend.channels import VERSION
from backend.organic_links import test_tags
from backend.organic_scope import local_day, measurement
from frontend.commerce import commerce_totals
from frontend.organic_conversions import outcomes
from frontend.organic_data import days

MISSING = "Unavailable"
NO_LINK = "Tracking not configured"
NA = "Not applicable"
PAID_COLUMNS = ("Platform", "Actual spend", "Tracked website sessions", "Verified attributed orders", "Status")
ORGANIC_COLUMNS = ("Channel", "Content published", *PAID_COLUMNS[2:])
PAID_CHANNELS = {"Google Ads": "Google Paid Search", "Facebook Ads": "Meta Paid — Facebook",
                 "Instagram Ads": "Meta Paid — Instagram", "ChatGPT Ads": "ChatGPT Paid",
                 "Meta · Unspecified": "Meta Paid — Platform Unknown"}
CHANNELS = {"Facebook": "facebook", "Instagram": "instagram", "Shopify Blog": "shopify"}


def count(value):
    return f"{value:,.0f}" if measurement(value) else MISSING


def money(values):
    return " / ".join(f"{code} {amount:,.2f}" for code, amount in sorted(values.items())
                      if code and measurement(amount)) or MISSING


def window(data, source):
    rows = [r for r in data.get("coverage", []) if r["source"] == source]
    return rows[0] if len(rows) == 1 and rows[0].get("complete") and not data.get("error") else {}


def state(data, source, available):
    run = next((r for r in data.get("latest_runs", []) if r["source"] == source), {})
    scope = window(data, source)
    if not available or not scope:
        return "unavailable"
    if scope.get("stale") or run.get("status", "succeeded") != "succeeded":
        return "partial"
    return "current"


def store_summary(data, start, end):
    shop, ga = window(data, "shopify_orders"), window(data, "ga4_store")
    orders, traffic = data.get("orders", []), data.get("ga4", [])
    totals = {}
    if shop and all(r.get("shop") == shop.get("account") and measurement(r.get("purchases"))
                    and measurement(r.get("revenue")) and r.get("currency") for r in orders):
        totals = commerce_totals(data)
    # The service returns a measured zero row for a complete window with no eligible orders.
    sales = {code: v["revenue"] for code, v in totals.items()}
    purchases = sum(r["purchases"] for r in totals.values()) if totals else None
    sessions = None
    if ga and traffic and all(r.get("property_id") == ga.get("account") and
                              measurement(r.get("sessions")) for r in traffic):
        sessions = fsum(r["sessions"] for r in traffic)
    last = shop.get("last_eligible_order")
    last = date.fromisoformat(str(last)) if last else None
    return {"sales": sales, "orders": purchases, "sessions": sessions,
            "last": last if purchases == 0 and last and not start <= last <= end else None,
            "shop": state(data, "shopify_orders", bool(totals)),
            "ga": state(data, "ga4_store", sessions is not None)}


def change(now, previous, current_data, previous_data, field):
    """Compare only the same, fully covered property/shop in its own currency and zone."""
    source = "ga4_store" if field == "sessions" else "shopify_orders"
    a, b = window(current_data, source), window(previous_data, source)
    if any(a.get(k) != b.get(k) for k in ("account", "timezone", "currency")):
        return None
    status = "ga" if field == "sessions" else "shop"
    if now[status] != "current" or previous[status] != "current":
        return None
    value, prior = now[field], previous[field]
    if field == "sales":
        if len(value) != 1 or value.keys() != prior.keys():
            return None
        value, prior = sum(value.values()), sum(prior.values())
    if prior == 0:
        return "Prior period 0"
    return f"{(value - prior) / prior:+.0%}"


def paid_value(data, channel, source):
    if not channel:
        return MISSING
    coverage = window(data, source)
    ga = source == "ga4_channels"
    if not coverage:
        return MISSING
    key, metric, account = (("channel_ga4", "sessions", "property_id") if ga else
                            ("orders", "attributed_purchases", "shop"))
    rows = [r for r in data.get(key, []) if r.get("channel") == channel and
            r.get("classification_version") == VERSION and r.get("attribution_scope") == "paid"
            and not r.get("is_test") and not r.get("is_owner")
            and not test_tags(r.get("raw_attribution") or {}) and not test_tags(r.get("original_utm") or {})]
    if not rows or any(r.get(account) != coverage.get("account") or
                       r.get("timezone") != coverage.get("timezone") or not measurement(r.get(metric))
                       for r in rows):
        return MISSING
    return count(fsum(r[metric] for r in rows))


def spend_totals(rows):
    """Raw account delivery includes boosts. Placement rows never enter this sum."""
    totals = defaultdict(list)
    active = [r for r in rows if r["Status"] not in {"No account connected", "Not connected", "No successful import yet"}]
    for row in active:
        if row.get("Status") != "Definition conflict" and measurement(row.get("Spend")) and row.get("Currency"):
            totals[row["Currency"]].append(row["Spend"])
    result = {code: fsum(values) for code, values in totals.items()}
    complete = all(r["Status"] == "Imported" and measurement(r.get("Spend")) and r.get("Currency") for r in active)
    if not complete:
        result = {k: v for k, v in result.items() if v > 0 or all(
            r.get("Status") == "Imported" and measurement(r.get("Spend"))
            for r in active if r.get("Currency") in (None, k))}
    return result, ("current" if complete else "partial") if result else "unavailable"


def paid_rows(rows, placements, meta, data):
    """Attribute once per named channel even when multiple accounts share it."""
    grouped = defaultdict(list)
    for row in rows:
        if row["Status"] in {"No account connected", "Not connected", "No successful import yet"}:
            continue
        if row["Platform"] == "Meta Ads" and placements and meta.get("platform_coverage") and not any(
                i.get("metric") == "spend" or "platform rows" in i.get("issue", "").lower()
                or "counterpart" in i.get("issue", "") for i in meta.get("platform_reconciliation", [])):
            for placement in placements:
                label = placement["Platform"]
                if label.startswith("Meta · "):
                    label = "Other Meta placements"
                grouped[label].append(placement)
        else:
            grouped[row["Platform"]].append(row)
    for name, channel in PAID_CHANNELS.items():
        if any(paid_value(data, channel, s) != MISSING for s in ("ga4_channels", "shopify_orders")):
            grouped.setdefault(name, [])
    result = []
    for name, accounts in grouped.items():
        channel = PAID_CHANNELS.get(name)
        sessions = paid_value(data, channel, "ga4_channels")
        orders = paid_value(data, channel, "shopify_orders")
        amounts, status = spend_totals(accounts)
        if name == "Other Meta placements":
            sessions = orders = NA
        if not accounts:
            label = "Source only"
        elif status == "unavailable":
            label = "On demand" if accounts[0]["Status"] == "Report on demand" else "Spend unavailable"
        elif status == "partial":
            label = "Partial spend"
        elif name == "Meta Ads":
            label = "No placement split"
        elif not channel:
            label = "Spend only"
        elif sessions == orders == MISSING:
            label = "No verified match" if window(data, "ga4_channels") and window(data, "shopify_orders") else "Partial tracking"
        else:
            label = "Partial tracking" if MISSING in (sessions, orders) else "Tracked"
        result.append(dict(zip(PAID_COLUMNS, (name, money(amounts) if accounts else NA, sessions, orders, label))))
    return result


def tracked(result, label, metric):
    if result.get(metric) is not None:
        return count(result[metric])
    return NO_LINK if result.get(label + " attribution") == NO_LINK else MISSING


def organic_rows(catalog, insights, data, start, end):
    runs = {r["source"]: r for r in catalog.get("sources", [])}
    rows, enquiries, gaps, untracked = [], [], [], []
    for label, source in CHANNELS.items():
        items = [r for r in catalog.get("items", []) if r["source"] == source]
        ids = {str(i["external_id"]) for i in items if i.get("external_id")
               and (day := local_day(i.get("published_at"))) and start <= day <= end}
        known = (not catalog.get("error") and (items or runs.get(source, {}).get("status") == "succeeded")
                 and all(i.get("external_id") and local_day(i.get("published_at")) for i in items))
        published = len(ids) if known else None
        result = outcomes(data, label)
        visits = tracked(result, "GA4", "Tagged sessions")
        orders = tracked(result, "Shopify", "Shopify orders")
        if result["Verified organic enquiries"] is not None:
            enquiries.append(f"{label} {count(result['Verified organic enquiries'])}")
        if source == "shopify":
            available = any(r.get("scope") == "organic" and r.get("traffic_scope") == "landing_sessions"
                            and r.get("landing_sessions") is not None for r in insights.get("rows", []))
            status = "No organic landing data" if not available else "Landing data available"
        else:
            observations = [r for r in insights.get("social", []) if r["source"] == source and r.get("verified")]
            verified = {str(r["external_id"]) for r in observations if r.get("expected") and
                        set(r["expected"]).issubset(r["verified"])}
            available = bool(ids) and ids <= verified and runs.get(source + "_insights", {}).get("status") == "succeeded"
            status = "Insights available" if available else "Partial insights" if observations else "No verified post data"
            if ids and not available:
                gaps.append(label)
            not_set = {str(r["external_id"]) for r in data.get("tracking", [])
                       if r["source"] == source and r["state"] == NO_LINK}
            if ids & not_set:
                untracked.append(label)
        if published is None:
            status = "Catalog unavailable"
        elif runs.get(source, {}).get("status") != "succeeded":
            status = "Partial catalog"
        elif source != "shopify" and not ids:
            status = "No new posts"
        if "Ambiguous attribution" in (result["GA4 attribution"], result["Shopify attribution"]):
            status = "Ambiguous tags"
        rows.append(dict(zip(ORGANIC_COLUMNS, (label, count(published), visits, orders, status))))
    complete = all(row["Status"] in ("Insights available", "Landing data available", "No new posts") and
                   all(row[k] not in (MISSING, NO_LINK) for k in ORGANIC_COLUMNS[2:4]) for row in rows)
    complete = complete and all(state(data, src, True) == "current" for src in ("ga4_channels", "shopify_orders"))
    status = "current" if complete else "partial" if any(r["Content published"] != MISSING for r in rows) else "unavailable"
    return rows, status, enquiries, gaps, untracked


def trend_series(metric, start, end, data, ads, store, spend):
    """Use only measured days. Require all contributing accounts per spend day."""
    calendar = days(start, end)
    if metric == "Website sessions":
        ga = window(data, "ga4_store")
        daily = {str(r["day"]): r["sessions"] for r in data.get("sessions_daily", [])
                 if r.get("property_id") == ga.get("account") and ga and store["sessions"] is not None}
        return {"sessions": [daily.get(d) for d in calendar]}
    if metric == "Store sales":
        by_currency = defaultdict(dict)
        for row in data.get("sales_daily", []):
            if row["shop"] == window(data, "shopify_orders").get("account"):
                by_currency[row["currency"]][str(row["day"])] = row["revenue"]
        return {code: [by_currency[code].get(d) for d in calendar] for code in store["sales"]}
    series = defaultdict(dict)
    groups = defaultdict(list)
    for account in ads:
        if (account.get("Currency") in spend and measurement(account.get("Spend"))
                and account["Status"] != "Definition conflict"):
            groups[account["Currency"], account["Platform"]].append(account)
    for (code, platform), accounts in groups.items():
        sources = []
        for account in accounts:
            by_day = defaultdict(list)
            for row in account.get("daily", []):
                by_day[str(row["day"])].append(row.get("spend"))
            sources.append({k: fsum(v) for k, v in by_day.items() if all(map(measurement, v))})
        series[code][platform] = [fsum(a[d] for a in sources) if all(d in a for a in sources)
                                  else None for d in calendar]
    return dict(series)
