"""Online store conversion. No order counts or GA4 denominators."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from psycopg2.extras import execute_values

from backend.commerce import shopify_query
from backend.connectors.content import ContentError
from backend.repositories import database

QUERY = """
query StoreSessions($query: String!) {
  shop { createdAt ianaTimezone myshopifyDomain }
  shopifyqlQuery(query: $query) { parseErrors tableData { rows } }
}
"""


def validate(rows, first, last):
    """Reject partial, duplicated and out-of-range reports before writing anything."""
    counts = {}
    for row in rows:
        day = date.fromisoformat(row["day"])
        fields = [str(row[key]) for key in ("sessions", "sessions_that_completed_checkout")]
        if day in counts or not first <= day <= last or not all(v.isdecimal() for v in fields):
            raise ContentError("Invalid or duplicate Shopify session day.")
        sessions, completed = map(int, fields)
        if completed > sessions:
            raise ContentError("Invalid Shopify checkout count.")
        counts[day] = (sessions, completed)
    if not counts or len(counts) != (last - first).days + 1:
        raise ContentError("Incomplete Shopify sessions report. Previous import retained.")
    return counts


def insert_days(cur, org, shop, zone, opened, counts):
    # Append only. No rolling deletion or replacement of previously saved days.
    execute_values(cur, """insert into public.marketing_shopify_sessions_daily
        (organization_id,shop,timezone,shop_opened,day,sessions,completed) values %s
        on conflict (organization_id,shop,day) do nothing""",
        [(org, shop, zone, opened, day, n, completed) for day, (n, completed) in counts.items()])


class HistoricalRevision(ContentError):
    """All requested days exist, but the append-only legacy readings differ."""
    def __init__(self, matched, total):
        self.matched = matched
        super().__init__(f"Shopify revised {total-matched}/{total} legacy session days. Original readings retained. Human sessions sync separately.")


def sync(client, org, shop, token, days):
    with database() as cur:
        cur.execute("""select timezone from marketing_commerce_coverage
                       where organization_id=%s and source='shopify_orders' and account=%s""", (org, shop))
        scope = cur.fetchone()
    if not scope:
        raise ContentError("Shopify sessions need an imported shop and reporting time zone.")
    zone = scope["timezone"]
    last = datetime.now(ZoneInfo(zone)).date() - timedelta(days=1)
    first = last - timedelta(days=min(days, 365) - 1)
    query = ("FROM sessions SHOW sessions, sessions_that_completed_checkout TIMESERIES day "
             f"SINCE {first} UNTIL {last} ORDER BY day ASC LIMIT 365")
    data = shopify_query(client, shop, token, QUERY, {"query": query})
    source, report = data["shop"], data["shopifyqlQuery"]
    if source["myshopifyDomain"] != shop or source["ianaTimezone"] != zone or report["parseErrors"]:
        raise ContentError("Check ShopifyQL, store identity and reporting time zone.")
    opened = datetime.fromisoformat(source["createdAt"].replace("Z", "+00:00")).astimezone(ZoneInfo(zone)).date()
    rows = [row for row in report["tableData"]["rows"] if date.fromisoformat(row["day"]) >= opened]
    counts = validate(rows, max(first, opened), last)
    with database() as cur:
        insert_days(cur, org, shop, zone, opened, counts)
        cur.execute("""select day,sessions,completed from marketing_shopify_sessions_daily
                       where organization_id=%s and shop=%s and timezone=%s and shop_opened=%s
                       and day between %s and %s""", (org, shop, zone, opened, first, last))
        reviewed = {r["day"]: (r["sessions"], r["completed"]) for r in cur.fetchall()}
    if reviewed.keys() != counts.keys():
        raise ContentError("Incomplete saved Shopify session coverage.")
    if reviewed != counts:
        raise HistoricalRevision(sum(reviewed[d] == counts[d] for d in counts), len(counts))
    return len(counts)
