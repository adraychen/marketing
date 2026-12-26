"""Read-only ShopifyQL capability check for the existing scheduled worker."""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from backend.commerce import CONTEXT_QUERY, shopify_query
from backend.connectors.content import SHOPIFY_VERSION, shopify_token
from backend.content_jobs import environment, finish
from backend.repositories import database
from backend.shopify_sessions import QUERY

SOURCE = "shopify_human_check"


def audit():
    org = environment("CONTENT_ORGANIZATION_ID")
    shop = environment("CONTENT_SHOPIFY_SHOP")
    if not org or not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop):
        return
    with database() as cur:
        cur.execute("select 1 from marketing_content_sync_runs where organization_id=%s and source=%s",
                    (org, SOURCE))
        if cur.fetchone():
            return
    evidence = []
    stage = "authorization"
    try:
        with httpx.Client(timeout=25, follow_redirects=False) as client:
            token = environment("CONTENT_SHOPIFY_ACCESS_TOKEN") or shopify_token(
                client, shop, environment("CONTENT_SHOPIFY_CLIENT_ID"), environment("CONTENT_SHOPIFY_CLIENT_SECRET"))
            context = shopify_query(client, shop, token, CONTEXT_QUERY)
            scopes = {s["handle"] for s in context["currentAppInstallation"]["accessScopes"]}
            zone = ZoneInfo(context["shop"]["ianaTimezone"])
            last = datetime.now(zone).date() - timedelta(days=1)
            opened = datetime.fromisoformat(context["shop"]["createdAt"].replace("Z", "+00:00")).astimezone(zone).date()
            evidence.append(f"{SHOPIFY_VERSION} read_reports={'read_reports' in scopes} {zone} opened={opened}")

            def query(body, limit=""):
                data = shopify_query(client, shop, token, QUERY, {
                    "query": f"FROM sessions SHOW sessions {body} SINCE {a} UNTIL {b}{limit}"})
                report = data["shopifyqlQuery"]
                if report["parseErrors"]:
                    evidence.append("ShopifyQL parse error")
                    raise ValueError
                return report["tableData"]["rows"]

            for a, b in [(date(2026, 9, 17), date(2026, 12, 15)), (date(2026, 12, 1), date(2026, 12, 25)),
                         *((last - timedelta(days=n-1), last) for n in (7, 30, 90)),
                         (opened, last), (date(2026, 11, 10), date(2026, 11, 18))]:
                if a == date(2026, 9, 17):
                    stage = "daily"
                    rows = query("WHERE human_or_bot_session = 'human' GROUP BY day", " LIMIT 100")
                    daily = {date.fromisoformat(r["day"]): int(r["sessions"]) for r in rows}
                    evidence.append(f"days={len(daily)} sum={sum(daily.values())}")
                    if len(daily) != len(rows) or not all(a <= d <= b for d in daily):
                        raise ValueError
                stage = "grouped"
                rows = query("GROUP BY human_or_bot_session")
                groups = {str(r["human_or_bot_session"]).lower(): int(r["sessions"]) for r in rows}
                evidence.append(f"{a}/{b} human={groups.get('human')} bot={groups.get('bot')} total={sum(groups.values())}")
                if a == date(2026, 9, 17) and groups.get("human") != sum(daily.values()):
                    raise ValueError
        finish(org, SOURCE, "succeeded", len(daily), " | ".join(evidence))
    except Exception as exc:
        finish(org, SOURCE, "failed", message=" | ".join(evidence + [stage, type(exc).__name__]))
