"""Separate tagged GA4 sessions from Shopify last-visit orders."""
from backend.organic_links import SOURCES, tracked_url
from backend.channels import VERSION

from backend.organic_outcomes import GA, SHOP, outcomes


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
