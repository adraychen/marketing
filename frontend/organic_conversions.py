"""Separate tagged GA4 sessions from Shopify last-visit orders."""
from backend.organic_links import SOURCES, test_tags, tracked_url
from backend.channels import VERSION

GA = {"Tagged sessions": "sessions", "Engaged sessions": "engaged_sessions",
      "Product views": "product_views", "Adds to cart": "add_to_carts", "Checkouts": "checkouts",
      "GA4 purchases": "ga4_purchases", "GA4 revenue": "ga4_purchase_revenue"}
SHOP = {"Shopify orders": "purchases", "Shopify revenue": "revenue"}


def outcomes(data, platform, external_id=None):
    channel = "Shopify Blog / Organic Search" if platform == "Shopify Blog" else platform + " Organic Content"
    source_name = SOURCES.get(platform)
    def matches(r):
        return (r.get("source") == source_name and
                (external_id is None or str(r.get("external_id")) == str(external_id)))
    tracking = {r["state"] for r in data.get("tracking", []) if matches(r)}
    enquiries = [r["count"] for r in data.get("enquiries", []) if matches(r)]
    result = {"Verified organic enquiries": sum(enquiries) if enquiries else None,
              "Enquiry basis": "Confirmed unpaid conversations by enquiry date (Toronto)",
              "GA4 method": "Unique post tag and matching GA4 session and manual dimensions",
              "Shopify method": "Eligible order by creation date and uniquely tagged last visit"}
    for source, key, label, metrics, account in (
            ("ga4_channels", "channel_ga4", "GA4", GA, "property_id"),
            ("shopify_orders", "orders", "Shopify", SHOP, "shop")):
        coverage = [r for r in data.get("coverage", []) if r["source"] == source]
        run = next((r for r in data.get("latest_runs", []) if r["source"] == source), {})
        window = coverage[0] if len(coverage) == 1 else {}
        first, last = window.get("start_day"), window.get("end_day")
        result[label + " import coverage"] = f"{first} to {last}" if first and last else None
        result[label + " time zone"] = window.get("timezone")
        result[label + " last successful import"] = window.get("collected_at")
        result[label + " latest sync"] = " · ".join(str(v) for v in (
            run.get("status"), run.get("finished_at"), run.get("message")) if v) or None
        rows = [r for r in data.get(key, []) if r.get("channel") == channel and r.get("content_id")
                and not r.get("is_test") and not r.get("is_owner") and not test_tags(r.get("raw_attribution") or {})
                and r.get("attribution_scope") == "organic" and r.get("classification_version") == VERSION
                and (external_id is None or str(r["content_id"]) == str(external_id))]
        scopes = {(r.get(account), r.get("currency"), r.get("timezone")) for r in rows}
        if data.get("error"):
            state = "Report request failed"
        elif not coverage:
            state = {"failed": "Import failed", "skipped": "Import skipped"}.get(run.get("status"), "Data not imported")
        elif len(coverage) != 1 or len(scopes) > 1 or any(
                window.get(k) and window[k] != r.get(field)
                for r in rows for k, field in (("account", account), ("currency", "currency"), ("timezone", "timezone"))):
            state = "Multiple reporting scopes"
        elif not window.get("complete"):
            state = "Outside import coverage"
        elif not rows:
            if "Ambiguous attribution" in tracking:
                state = "Ambiguous attribution"
            elif "Tracking configured" in tracking:
                state = "Tracking configured but no matched activity"
            elif "tracking" in data:
                state = "Tracking not configured"
            else:
                state = "No matched tags"
        else:
            state = "Stale import" if window.get("stale") else "Verified attributed activity"
        if state not in ("Verified attributed activity", "Stale import"):
            rows = []
        result[label + " attribution"] = state
        result[label + " attribution detail"] = {
            "Tracking not configured": "No saved or discovered unique tracking link for this selection.",
            "Tracking configured but no matched activity": "No qualifying unique tag in the covered dates. This does not establish zero.",
            "Ambiguous attribution": "Shared, conflicting or paid tracking identifiers. No credit assigned.",
            "Report request failed": "Retry the website report. Check the API connection.",
            "Data not imported": "No successful coverage recorded. Run the configured content worker.",
            "Outside import coverage": "Full period unavailable. Refresh missing dates on the configured content worker.",
            "No matched tags": ("No verified unique manual session tag in the imported period." if label == "GA4"
                                else "No eligible order with a verified unique last-visit tag in the imported period."),
            "Stale import": "Last import is over 48 hours old. Refresh the source.",
            "Multiple reporting scopes": "Check the source account, time zone and currency.",
        }.get(state)
        result[label + " currency"] = rows[0].get("currency") if rows else window.get("currency")
        for title, field in metrics.items():
            values = [r.get(field) for r in rows]
            result[title] = sum(map(float, values)) if values and None not in values else None
    sessions, purchases = result["Tagged sessions"], result["GA4 purchases"]
    orders, revenue = result["Shopify orders"], result["Shopify revenue"]
    result["GA4 purchases / sessions %"] = 100 * purchases / sessions if sessions and purchases is not None else None
    result["Shopify average order value"] = revenue / orders if orders and revenue is not None else None
    return result


def attach(row, data, item=False):
    platform = row["Platform"]
    if platform not in SOURCES:
        return
    if platform != "Shopify Blog":
        # Never keep a legacy landing-page or mixed session fallback.
        row["Website sessions"] = row["Conversions"] = None
    identifier = row.get("Platform ID") if item else None
    if item and not identifier:
        return
    result = outcomes(data, platform, identifier)
    row.update(result)
    if result["Tagged sessions"] is not None or result["GA4 purchases"] is not None:
        if platform != "Shopify Blog":
            row["Website sessions"] = result["Tagged sessions"]
            row["Conversions"] = result["GA4 purchases"]
            row["Conversion source"] = "GA4 manual tags"
    if row.get("Data status") == "Unavailable" and any(result[k] is not None for k in (*GA, *SHOP, "Verified organic enquiries")):
        row["Data status"] = "Partial"


def links(rows, destination):
    return [{"Content": r["Content"], "Platform": r["Platform"], "Content ID": r["Content ID"],
             "Tracking URL": tracked_url(destination, r["Platform"], r["Content ID"])}
            for r in rows if r["Platform"] in SOURCES and r.get("Content ID")]


def paid_evidence(meta, commerce, start, end):
    """Parallel evidence only. There is no transaction key in placement reports."""
    rows = []
    for r in meta.get("platform_daily", []):
        if (r.get("website_purchases") or 0) > 0:
            rows.append({"Source": "Meta placement", "Platform": r.get("publisher_platform"),
                         "Date": r["day"], "Purchases": r["website_purchases"],
                         "Value": r.get("website_purchase_value"), "Currency": r.get("currency"),
                         "Campaign": r.get("campaign_name"), "Ad or content tag": r.get("ad_name")})
    for key, label, count, value in (("channel_ga4", "GA4 session", "ga4_purchases", "ga4_purchase_revenue"),
                                     ("orders", "Shopify last visit", "purchases", "revenue")):
        for r in commerce.get(key, []):
            if (r.get("attribution_scope") != "paid" or r.get("classification_version") != VERSION
                    or not r.get("channel", "").startswith("Meta Paid") or not r.get(count)):
                continue
            tags = r.get("raw_attribution") or {}
            rows.append({"Source": label, "Platform": tags.get("source"),
                         "Date": str(r.get("day") or r.get("first_order_at") or "")[:10],
                         "Purchases": r[count], "Value": float(r[value]) if r.get(value) is not None else None,
                         "Currency": r.get("currency"), "Campaign": tags.get("campaign"),
                         "Ad or content tag": tags.get("content")})
    return rows
