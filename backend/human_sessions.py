"""Shopify human sessions, independently verified against aggregate reports."""
from datetime import date, datetime, timedelta
import re
import time
from zoneinfo import ZoneInfo

import httpx
from psycopg2.extras import execute_values

from backend.commerce import shopify_query
from backend.connectors.content import ContentError, shopify_token
from backend.repositories import database
from backend.shopify_sessions import QUERY, insert_days, validate

SOURCE = "shopify_human_sessions"


def count(value):
    if not str(value).isascii() or not str(value).isdecimal():
        raise ContentError("Invalid Shopify session measurement.")
    return int(value)


def verified_days(rows, grouped, first, last):
    daily = {}
    for row in rows:
        day = date.fromisoformat(row["day"])
        if not first <= day <= last or day in daily:
            raise ContentError("Inconsistent Shopify reporting dates.")
        daily[day] = count(row["sessions"])
    totals = [count(r["sessions"]) for r in grouped if str(r["human_or_bot_session"]).lower() == "human"]
    if (totals != [sum(daily.values())] and not (not totals and daily and not any(daily.values()))) or len(daily) != (last-first).days + 1:
        raise ContentError("Incomplete or unreconciled human session report.")
    return daily


def sync(client, org, shop, token):
    def request(query):
        for attempt in range(4):
            try:
                data = shopify_query(client, shop, token, QUERY, {"query": query})
                break
            except (httpx.TransportError, ContentError):
                if attempt == 3:
                    raise
                time.sleep(2 ** (attempt+1))
        report = data["shopifyqlQuery"]
        if data["shop"]["myshopifyDomain"] != shop or report["parseErrors"]:
            raise ContentError("Check Shopify store and ShopifyQL session fields.")
        return data["shop"], report["tableData"]["rows"]

    with database() as cur:
        cur.execute("select timezone from marketing_commerce_coverage where organization_id=%s "
                    "and source='shopify_orders' and account=%s", (org, shop))
        zone = cur.fetchone()["timezone"]
        last = datetime.now(ZoneInfo(zone)).date() - timedelta(days=1)
        cur.execute("""select day from marketing_shopify_sessions_daily where organization_id=%s
            and shop=%s and timezone=%s and shopify_human_sessions is not null""", (org, shop, zone))
        saved = {r["day"] for r in cur.fetchall()}

    def read(fields, first, end):
        source, rows = request(f"FROM sessions SHOW {fields} SINCE {first} UNTIL {end} LIMIT 100")
        if source["ianaTimezone"] != zone:
            raise ContentError("Shopify reporting timezone changed.")
        return source, rows

    grouped = "sessions GROUP BY human_or_bot_session"
    source, _ = read(grouped, last, last)
    opened = datetime.fromisoformat(source["createdAt"].replace("Z", "+00:00")).astimezone(ZoneInfo(zone)).date()
    end = last
    imported = 0
    # Bounded date pages, with a rolling revision window and weekly full review.
    while end >= opened:
        first = max(opened, end - timedelta(days=89))
        days = {first + timedelta(days=i) for i in range((end-first).days+1)}
        if last.weekday() != 6 and days <= saved:
            if end != last:
                end = first - timedelta(days=1)
                continue
            first = max(first, last - timedelta(days=29))
        _, rows = read("sessions WHERE human_or_bot_session = 'human' TIMESERIES day", first, end)
        _, totals = read(grouped, first, end)
        daily = verified_days(rows, totals, first, end)
        # Existing funnel columns are mandatory. Supply fresh measurements only for new rows.
        funnel = {}
        if daily.keys() - saved:
            _, rows = read("sessions, sessions_that_completed_checkout TIMESERIES day", first, end)
            funnel = validate(rows, first, end)
            if any(n > funnel[d][0] for d, n in daily.items()):
                raise ContentError("Human sessions exceed Shopify sessions.")
        with database() as cur:
            if funnel:
                insert_days(cur, org, shop, zone, opened, funnel)
            execute_values(cur, """update marketing_shopify_sessions_daily s
                set shopify_human_sessions=v.n,human_synced_at=now()
                from (values %s) v(org,shop,zone,opened,d,n)
                where s.organization_id=v.org::uuid and s.shop=v.shop and s.timezone=v.zone
                and s.shop_opened=v.opened and s.day=v.d""",
                [(str(org), shop, zone, opened, d, n) for d, n in daily.items()])
            if cur.rowcount != len(daily):
                raise ContentError("Shopify day keys changed.")
        imported += len(daily)
        end = first - timedelta(days=1)
    return imported


def scheduled():
    from backend.content_jobs import environment, finish
    org = environment("CONTENT_ORGANIZATION_ID")
    shop = environment("CONTENT_SHOPIFY_SHOP")
    if not org or not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop):
        return
    if environment("SHOPIFY_SESSIONS_ENABLED").lower() not in {"true", "1", "yes"}:
        return
    with database() as cur:
        cur.execute("select pg_try_advisory_xact_lock(hashtextextended(%s,0)) as ok", (f"human:{org}",))
        if not cur.fetchone()["ok"]:
            return
        cur.execute("""select timezone from marketing_commerce_coverage where organization_id=%s
                       and account=%s and source='shopify_orders'""", (org, shop))
        scope = cur.fetchone()
        if not scope:
            return
        today = datetime.now(ZoneInfo(scope["timezone"])).date()
        cur.execute("""select 1 from marketing_content_sync_runs where organization_id=%s and source=%s
            and status='succeeded' and (finished_at at time zone %s)::date=%s""",
            (org, SOURCE, scope["timezone"], today))
        if cur.fetchone():
            return
        try:
            with httpx.Client(timeout=30, follow_redirects=False) as client:
                token = environment("CONTENT_SHOPIFY_ACCESS_TOKEN") or shopify_token(
                    client, shop, environment("CONTENT_SHOPIFY_CLIENT_ID"), environment("CONTENT_SHOPIFY_CLIENT_SECRET"))
                records = sync(client, org, shop, token)
        except Exception as exc:
            finish(org, SOURCE, "failed", message=f"Shopify human sessions unavailable ({type(exc).__name__}). Previous days retained." + (str(exc) if isinstance(exc, ContentError) else ""))
        else:
            finish(org, SOURCE, "succeeded", records)
