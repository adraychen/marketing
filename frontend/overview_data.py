"""Display formatting only. All figures come from the selected report snapshot."""
from datetime import datetime

from backend.organic_scope import REPORT_ZONE

MISSING = "Unavailable"
PAID_COLUMNS = ("Platform", "Spend (CAD)", "Impressions", "Clicks", "CTR", "CPC (CAD)", "Attributed conv.", "CPA (CAD)")
ORGANIC_COLUMNS = ("Platform", "Posts", "Organic Views", "Views", "Interactions", "Engagement Rate", "Comments", "GA4 visits")
SYNC_COLUMNS = ("Source", "Last success · Toronto", "History", "Selected dates", "Sync", "Status", "Notes")
KPI = {
    "sales": ("Store Sales", "Shopify current shop totals by order creation date, including taxes, shipping, discounts and refund adjustments."),
    "orders": ("Store Orders", "Unique paid or partially refunded Shopify orders. Excludes tests, cancellations and fully refunded orders."),
    "visits": ("Website Visits", "Shopify human sessions, excluding traffic classified as bots by Shopify. A visitor may generate multiple sessions."),
    "spend": ("Advertising Spend", "Reported CAD delivery across paid sources. Includes boosts once in Meta. Excludes budgets and other currencies."),
    "conversion": ("Order Conversion Rate", "Eligible Shopify orders divided by Shopify human sessions. Requires complete coverage and a positive session count."),
    "blended": ("Blended Cost per Order", "CAD ad spend divided by all eligible Shopify orders, including organic and direct orders. Requires complete coverage."),
}


def number(value, fmt=",.0f"):
    return format(value, fmt) if value is not None else "N/A"


def card_value(report, field):
    v = report["values"][field]
    if field == "blended" and report["values"]["orders"] == 0:
        return "N/A"
    if v is None:
        return MISSING
    if field in ("sales", "spend", "blended"):
        code = report["currency"] if field == "sales" else "CAD"
        return f"{code} {v:,.2f}"
    return number(v, ".3%" if field == "conversion" else ",.0f")


def paid_rows(report):
    for row in report["paid"]:
        conv = number(row["conversions"], ",.2f").removesuffix(".00")
        if row.get("partial_purchases"):
            conv += " (partial)"
        yield dict(zip(PAID_COLUMNS, (row["platform"], number(row["spend"], ",.2f"),
                    number(row["impressions"]), number(row["clicks"]), number(row["ctr"], ".2%"),
                    number(row["cpc"], ",.2f"), conv, number(row["cpa"], ",.2f"))))


def metric_text(row, field):
    value = row.get(field)
    result = number(value, ".2%" if field == "engagement" else ",.0f")
    count = row.get("coverage", {}).get(field)
    if value is not None and count and count < row["posts"]:
        result += f" ({count} of {row['posts']} posts)"
    return result


def organic_rows(report):
    for row in report["organic"]:
        label = row["platform"]
        if label == "Facebook" and "coverage" in row:
            label += " · Combined"
        elif label=="Instagram":
            label += " · All surfaces"
        fields = ("posts", "organic_views", "views", "interactions", "engagement", "comments", "visits")
        yield dict(zip(ORGANIC_COLUMNS, [label] + [metric_text(row, k) for k in fields]))


def organic_details(row):
    facebook = row["platform"] == "Facebook"
    fields = ("paid_views", "reactions", "link_clicks", "post_clicks") if facebook else (
        "likes",)
    parts = [f"{k.replace('_', ' ').capitalize()} {metric_text(row, k)}" for k in fields]
    if facebook and row.get("reach") is not None:
        parts.append("Viewers "+metric_text(row,"reach"))
    if facebook and row.get("per_post_range") and row["posts"] > 1:
        low, high = row["per_post_range"]
        count = row["coverage"]["reach"]
        label = "Viewers"
        parts.append(f"{label} per post {low:,}–{high:,} ({count} of {row['posts']} posts)")
    return row["platform"] + " · " + " · ".join(parts)


def sync_rows(report):
    for row in report["statuses"]:
        stamp = datetime.fromisoformat(row["success"]).astimezone(REPORT_ZONE) if row["success"] else None
        history = f"{row['first']} – {row['last']}" if row["first"] else "—"
        yield dict(zip(SYNC_COLUMNS, (row["label"], stamp.strftime("%b %d, %Y %H:%M") if stamp else "—",
                       history, row["coverage"], row["sync"].capitalize(), row["state"], row["note"] or "—")))


def visits_csv(report):
    import csv
    from io import StringIO
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(["Reporting date", "Website Visits", "Source"])
    for day, value in zip(report["days"], report["daily"]["visits"], strict=True):
        writer.writerow([day, value if value is not None else "N/A", report["visits_source"]])
    writer.writerow(["Total", number(report["values"]["visits"], ".0f"), report["visits_coverage"]])
    return out.getvalue()
