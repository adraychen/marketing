"""Display formatting only. All figures come from the selected report snapshot."""
from datetime import datetime

from backend.organic_scope import REPORT_ZONE

MISSING = "Unavailable"
PAID_COLUMNS = ("Platform", "Spend (CAD)", "Impressions", "Clicks", "CTR", "CPC (CAD)", "Attributed conv.", "CPA (CAD)")
ORGANIC_COLUMNS = ("Platform", "Posts", "Reach", "Views", "Interactions", "Engagement", "Link clicks", "GA4 visits")
SYNC_COLUMNS = ("Source", "Last success · Toronto", "History", "Selected dates", "Sync", "Status", "Notes")
KPI = {
    "sales": ("Store Sales", "Shopify current shop totals by order creation date, including taxes, shipping, discounts and refund adjustments."),
    "orders": ("Store Orders", "Unique paid or partially refunded Shopify orders. Excludes tests, cancellations and fully refunded orders."),
    "visits": ("Website Visits (GA4)", "Storewide GA4 sessions. One visitor can start several sessions."),
    "spend": ("Advertising Spend", "Reported CAD delivery across paid sources. Includes boosts once in Meta. Excludes budgets and other currencies."),
    "conversion": ("Store Conversion Rate", "Shopify online store sessions that completed checkout divided by Shopify online store sessions. Checkout sessions can include test activity."),
    "blended": ("Blended Cost per Order", "CAD ad spend divided by all eligible Shopify orders, including organic and direct orders. Requires complete coverage."),
}


def number(value, fmt=",.0f"):
    return format(value, fmt) if value is not None else "—"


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
        yield dict(zip(PAID_COLUMNS, (row["platform"], number(row["spend"], ",.2f"),
                    number(row["impressions"]), number(row["clicks"]), number(row["ctr"], ".2%"),
                    number(row["cpc"], ",.2f"), conv, number(row["cpa"], ",.2f"))))


def organic_rows(report):
    for row in report["organic"]:
        yield dict(zip(ORGANIC_COLUMNS, (row["platform"], number(row["posts"]), number(row["reach"]),
                    number(row["views"]), number(row["interactions"]), number(row["engagement"], ".2%"),
                    number(row["link_clicks"]), number(row["visits"]))))


def sync_rows(report):
    for row in report["statuses"]:
        stamp = datetime.fromisoformat(row["success"]).astimezone(REPORT_ZONE) if row["success"] else None
        history = f"{row['first']} – {row['last']}" if row["first"] else "—"
        yield dict(zip(SYNC_COLUMNS, (row["label"], stamp.strftime("%b %d, %Y %H:%M") if stamp else "—",
                       history, row["coverage"], row["sync"].capitalize(), row["state"], row["note"] or "—")))
