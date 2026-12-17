"""Shopify attribution is optional evidence. Only canonical orders supply money and counts."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
import re

from psycopg2.extras import Json

from backend.commerce import shopify_query
from backend.repositories import database

REPORT = """query Marketing($query:String!) {
  shopifyqlQuery(query:$query) { parseErrors tableData { rows } }
}"""
JOURNEY = """query Visits($ids:[ID!]!) {
  nodes(ids:$ids) { ... on Order { id customerJourneySummary {
    ready firstVisit { ...Visit } lastVisit { ...Visit }
  } } }
}
fragment Visit on CustomerVisit {
  occurredAt source sourceType utmParameters { source medium campaign content term }
}
"""
UNKNOWN = "Unattributed"
EMPTY = {"", "unknown", "none", "(none)", "unattributed", "unassigned", "(not set)", "null"}
LABELS = {"fb": "Facebook", "ig": "Instagram", "chatgpt": "ChatGPT", "chatgpt.com": "ChatGPT",
          "facebook.com": "Facebook", "instagram.com": "Instagram", "meta_ads": "Meta",
          "google_ads": "Google", "reddit_ads": "Reddit", "chatgpt_ads": "ChatGPT"}


def clean(value):
    # Never display raw URLs, query strings, email addresses or arbitrary campaign text.
    value = str(value or "").strip().lower()
    if value == "(direct)":
        return "direct"
    if value in EMPTY or not re.fullmatch(r"[a-z][a-z0-9 ._-]{0,60}", value):
        return ""
    return value


def classify(report, journey, legacy):
    last = journey.get("lastVisit") or {}
    utm = last.get("utmParameters") or legacy or {}
    marketing = clean(report.get("marketing_channel"))
    referral = clean(report.get("referring_channel"))
    traffic = clean(report.get("traffic_type"))
    if marketing or referral or traffic or clean(report.get("utm_source")):
        medium = clean(report.get("utm_medium"))
        marketing = marketing or clean(report.get("utm_source"))
    else:
        referral = clean(last.get("source"))
        medium = clean(utm.get("medium"))
        marketing = clean(utm.get("source"))
    if not traffic:
        if medium in {"paid", "paid_social", "paid_search", "cpc", "ppc", "cpm", "display"}:
            traffic = "paid"
        elif medium in {"organic", "organic_search", "organic_social"}:
            traffic = "organic"
        elif medium in {"email", "referral", "affiliate", "sms"}:
            traffic = medium
    if traffic == "direct" or ((referral or marketing) == "direct" and not traffic):
        return "Direct", "Direct"
    if marketing.endswith("_ads") and not traffic:
        traffic = "paid"
    source = referral or marketing
    if source in {"social", "paid_social", "organic_social", "search", "paid_search", "referral"}:
        source = clean(report.get("utm_source")) or marketing or source
    if not source or source == "direct":
        return UNKNOWN, "Unknown"
    label = LABELS.get(source, source.replace("_", " ").title())
    if traffic == "paid" and label in {"Google", "Reddit", "ChatGPT", "Meta"}:
        label += " Ads"
    return label, traffic.replace("_", " ").title() or "Unspecified"


def summarize(data, shop, days, values):
    grouped = defaultdict(lambda: [0, Decimal(0)])
    for row in data.get("sales_daily", []):
        if row["shop"] == shop.get("account") and days[0] <= row["day"] <= days[-1]:
            group = grouped[row.get("channel_key", (UNKNOWN, "Unknown"))]
            group[0] += row["purchases"]
            group[1] += Decimal(str(row["revenue"]))
    rows = [dict(channel=k[0], traffic=k[1], orders=n, sales=s if values["sales"] is not None else None)
            for k, (n, s) in sorted(grouped.items())]
    known = sum(r["orders"] for r in rows if r["channel"] != UNKNOWN)
    return dict(rows=rows, identified=known, coverage=known / values["orders"] if values["orders"] else None)


def report_rows(client, shop, token, first, end):
    sql = ("FROM sales SHOW orders, total_sales GROUP BY order_id, marketing_channel, referring_channel, "
           "traffic_type, utm_campaign, utm_source, utm_medium, utm_content, utm_term "
           f"SINCE {first} UNTIL {end} WITH LAST_NON_DIRECT_CLICK_ATTRIBUTION LIMIT 1000")
    result = shopify_query(client, shop, token, REPORT, {"query": sql})["shopifyqlQuery"]
    if result.get("parseErrors"):
        raise ValueError("Attribution report rejected")
    rows = result["tableData"]["rows"]
    if len(rows) >= 1000:
        if first == end:
            raise ValueError("Shopify report truncated")
        mid = first + (end-first)//2
        yield from report_rows(client, shop, token, first, mid)
        yield from report_rows(client, shop, token, mid+timedelta(days=1), end)
    else:
        yield from rows


def save(cur, org, shop, oid, report, journey):
    cur.execute("""insert into marketing_order_attribution as a
        (organization_id,shop,order_id,report,journey) values (%s,%s,%s,%s,%s)
        on conflict (organization_id,shop,order_id) do update set
        report=case when excluded.report='{}' then a.report else excluded.report end,
        journey=case when excluded.journey='{}' then a.journey else excluded.journey end,
        collected_at=now()""", (org, shop, oid, Json(report), Json(journey)))
    visit = journey.get("lastVisit") or {}
    tags = visit.get("utmParameters") or {}
    if tags:
        from backend.commerce import channel_for
        tags = {k: str(v)[:250] for k, v in tags.items() if v}
        cur.execute("""update marketing_shopify_orders set utm=%s,attributed=%s,channel=%s
            where organization_id=%s and shop=%s and order_id=%s""",
            (Json(tags), bool(tags.get("source") and tags.get("medium")), channel_for(tags), org, shop, oid))


def sync(client, org, shop, token):
    with database() as cur:
        cur.execute("""select o.order_id,(o.created_at at time zone c.timezone)::date as day
            from marketing_shopify_orders o join marketing_commerce_coverage c
            on c.organization_id=o.organization_id and c.account=o.shop and c.source='shopify_orders'
            where o.organization_id=%s and o.shop=%s and o.eligible""", (org, shop))
        orders = {r["order_id"]: r["day"] for r in cur.fetchall()}
    if not orders:
        return 0, True
    reports, journeys, ok = {}, {}, True
    try:
        for row in report_rows(client, shop, token, min(orders.values()), max(orders.values())):
            if Decimal(row["orders__last_non_direct_click"] or 0) != 1:
                continue
            oid = "gid://shopify/Order/" + str(row["order_id"])
            if oid in orders:
                evidence = {k: str(v)[:250] for k, v in row.items() if v and
                            (k in {"marketing_channel", "referring_channel", "traffic_type"} or k.startswith("utm_"))}
                if oid in reports and reports[oid] != evidence:
                    ok = False
                    reports[oid] = {}
                else:
                    reports[oid] = evidence
    except Exception:
        ok = False
    ids = list(orders)
    for i in range(0, len(ids), 25):
        try:
            for node in shopify_query(client, shop, token, JOURNEY, {"ids": ids[i:i+25]})["nodes"]:
                journey = (node or {}).get("customerJourneySummary") or {}
                if journey.get("ready") and node["id"] in orders:
                    journeys[node["id"]] = journey
        except Exception:
            ok = False
    with database() as cur:
        for oid in reports.keys() | journeys.keys():
            save(cur, org, shop, oid, reports.get(oid, {}), journeys.get(oid, {}))
    return len(reports.keys() | journeys.keys()), ok
