"""Read only one delivery grain per paid source. Never join delivery to creatives."""
from collections import defaultdict
from datetime import date
from math import fsum
from decimal import Decimal

from backend import meta_accounts as policy
from backend.metrics import ratio
from backend.organic_scope import measurement

GOOGLE, META, REDDIT, GPT = "Google Ads", "Meta Ads", "Reddit Ads", "ChatGPT Ads"
PLATFORMS = (GOOGLE, META, REDDIT, GPT)
FACEBOOK, INSTAGRAM, OTHER = "Facebook Ads", "Instagram Ads", "Other Meta placements"
PLACEMENTS = {"facebook": FACEBOOK, "instagram": INSTAGRAM}


def accounts(cur, org, start, end, account_id=""):
    cur.execute("""select a.id,a.data,a.synced_from,a.synced_through
                   from marketing_ad_accounts a where a.organization_id=%s""", (org,))
    for account in cur.fetchall():
        info = account["data"]
        platform = info.get("platform", GOOGLE)
        args = (org, account["id"], start, end)
        compatible = True
        if platform == GOOGLE:
            cur.execute("""select day, currency, spend, impressions, clicks, conversions
                           from marketing_performance_daily where organization_id=%s and account_id=%s
                           and day between %s and %s and kind='campaigns'""", args)
            rows = cur.fetchall()
        elif platform == REDDIT:
            cur.execute("""select day, currency, data from marketing_paid_observations
                           where organization_id=%s and account_id=%s and day between %s and %s
                           and breakdown='base' and platform='Reddit Ads'""", args)
            raw = cur.fetchall()
            compatible = all(r["data"]["attribution"] == info["attribution"] for r in raw)
            rows = [dict(r["data"]["metrics"], day=r["day"], currency=r["currency"],
                         conversions=r["data"]["metrics"].get("purchases")) for r in raw]
        else:
            continue
        yield dict(platform=platform, rows=rows, currency=info.get("currency"), zone=info.get("timezone"),
                   first=account["synced_from"], last=account["synced_through"], compatible=compatible,
                   coverage_days=info.get("coverage_days"), synced=info.get("synced_at"))

    cur.execute(policy.SPEND_ACCOUNTS, (org,))
    wanted = policy.selected(account_id)
    stored = [a for a in cur.fetchall() if a["account_id"] in wanted]
    for account in stored:
        aid = account["account_id"]
        args = (org, account["account_id"], start, end)
        info = account["data"]
        cur.execute("""select day,ad_id,data from marketing_meta_ads_daily where organization_id=%s
                       and account_id=%s and day between %s and %s""", args)
        rows = [dict(r["data"], day=r["day"], ad_id=r["ad_id"],
                     conversions=r["data"].get("website_purchases"), account_id=aid) for r in cur.fetchall() if policy.allowed(aid,r["data"])]
        cur.execute("""select day,ad_id,publisher_platform,data from marketing_meta_platform_daily
                       where organization_id=%s and account_id=%s and day between %s and %s""", args)
        parts = [dict(r["data"], day=r["day"], ad_id=r["ad_id"], publisher_platform=r["publisher_platform"],
                      conversions=r["data"].get("website_purchases"), account_id=aid) for r in cur.fetchall() if policy.allowed(aid,r["data"])]
        yield dict(platform=META, account_id=aid, missing_account=len(stored)<len(wanted), rows=rows, currency=info.get("currency"), zone=info.get("timezone_name"),
                   first=account["synced_from"], last=account["synced_through"], synced=account["synced_at"],
                   spend_verified=account.get("spend_verified"), parts=parts, placement_state=info.get("publisher_platform", {}))

    cur.execute("""select data,start_day,end_day,synced_at from marketing_chatgpt_ads_reports
                   where organization_id=%s""", (org,))
    for account in cur.fetchall():
        info = account["data"]["account"]
        rows = [dict(r, day=date.fromisoformat(r["day"])) for r in account["data"]["daily"]
                if str(start) <= r["day"] <= str(end)]
        yield dict(platform=GPT, rows=rows, currency=info.get("currency_code"), zone=info.get("timezone"),
                   first=account["start_day"], last=account["end_day"], synced=account["synced_at"],
                   compatible=len({(r["ad_id"], r["day"]) for r in rows}) == len(rows))


def total(rows, key):
    values = [r.get(key) for r in rows]
    if not values or not all(map(measurement, values)):
        return None
    if key == "spend":
        return float(sum(Decimal(str(v)) for v in values))
    return fsum(values)


def reconciled(rows, parts, state):
    """Validate every ad-day before replacing the Meta display row with placements."""
    grouped = defaultdict(list)
    if state.get("state") != "available":
        return False
    for part in parts:
        grouped[part["ad_id"], part["day"]].append(part)
    for row in rows:
        day = str(row["day"])
        if not (state.get("start", "") <= day <= state.get("end", "")):
            return False
        children = grouped.pop((row["ad_id"], row["day"]), [])
        if not children or any(r.get("attribution_setting") != row.get("attribution_setting") for r in children):
            return False
        for key in ("spend", "clicks", "impressions"):
            subtotal = total(children, key)
            tolerance = .00001 if key == "spend" else 0
            if subtotal is None or not measurement(row.get(key)) or abs(subtotal - float(row[key])) > tolerance:
                return False
    return not grouped


def metrics(name, rows, complete):
    spend, impressions, clicks, conversions = (total(rows, k) for k in ("spend", "impressions", "clicks", "conversions"))
    settings = {r.get("attribution_setting") for r in rows}
    if name == "Total" or not complete or len(settings) > 1:
        conversions = None
    partial = False
    if name in (META, FACEBOOK, INSTAGRAM, OTHER) and conversions is None and len(settings) == 1:
        reported = [r["conversions"] for r in rows if measurement(r.get("conversions"))]
        if reported and sum(reported) > 0:
            conversions, partial = fsum(reported), True
    return dict(platform=name, partial_purchases=partial, spend=spend, impressions=impressions, clicks=clicks,
                ctr=ratio(clicks, impressions) if complete else None,
                cpc=ratio(spend, clicks) if complete else None,
                conversions=conversions, cpa=None if partial else ratio(spend, conversions))


def performance(accounts, days):
    """Daily series, card and overall table share the exact same unbroken observations."""
    by_source = defaultdict(list)
    for a in accounts:
        by_source[a["platform"]].append(a)
    daily, status, table, canonical = {}, {}, [], []
    for name in PLATFORMS:
        group = by_source[name]
        if name == GPT and not group:
            continue
        complete, notes, rows, parts = bool(group), [], [], []
        split = True
        for a in group:
            if (a["currency"] != "CAD" or not a.get("compatible", True)
                    or any(r.get("currency", "CAD") != "CAD" for r in a["rows"])):
                notes.append("Currency or reporting definition conflict. Account excluded.")
                complete = False
                continue
            if not (a["first"] and a["last"] and a["first"] <= days[0] <= days[-1] <= a["last"]):
                complete = False
            if name == REDDIT and not set(map(str, days)).issubset(a.get("coverage_days") or []):
                complete = False
            if a.get("missing_account"):
                complete = False
                notes.append("A selected Meta account has no successful import.")
            if name == META and a["rows"]:
                split &= reconciled(a["rows"], a["parts"], a["placement_state"])
                parts.extend(a["parts"])
            if (not a["rows"] and not (name == META and a.get("spend_verified"))) or any(not measurement(r.get("spend")) for r in a["rows"]):
                complete = False
            rows.extend(r for r in a["rows"] if measurement(r.get("spend")))
        zeros = set()
        if name == META and group and all(a.get("spend_verified") and not a.get("missing_account")
                and a["currency"] == "CAD" and a.get("zone") in ("America/Toronto","America/New_York","Canada/Eastern")
                for a in group):
            occupied = {r["day"] for a in group for r in a["rows"] + a["parts"]}
            # Spend only. Do not turn a missing metric on an existing row into zero.
            zeros = {d for d in days if d not in occupied and all(a["first"] <= d <= a["last"] for a in group)}
        empty_period = bool(days) and len(zeros) == len(days)
        if not rows and not empty_period:
            notes.append("No delivery rows for these dates.")
        elif not complete:
            notes.append("Only reported spend is available.")
        if not split:
            notes.append("Placement check failed. Showing unsplit Meta delivery once.")
        if name == META and split:
            for label in (FACEBOOK, INSTAGRAM, OTHER):
                subset = [r for r in parts if PLACEMENTS.get(r["publisher_platform"], OTHER) == label]
                if subset or label != OTHER:
                    table.append(metrics(label, subset, complete))
                    if empty_period:
                        table[-1].update(spend=0.0, impressions=0, clicks=0)
        else:
            table.append(metrics(name, rows, complete))
        canonical.extend(rows)
        grouped = defaultdict(list)
        for r in rows:
            grouped[r["day"]].append(r)
        daily[name] = [0.0 if d in zeros else total(grouped[d], "spend") for d in days]
        status[name] = dict(complete=complete, available=bool(rows) or empty_period, note=" ".join(notes))
    complete = all(s["complete"] for s in status.values())
    summary = metrics("Total", canonical, complete)
    if not canonical and status[META]["available"]:
        summary["spend"] = 0.0
    table.append(summary)
    spend = [fsum(v for v in values if v is not None) if any(v is not None for v in values) else None
             for values in zip(*daily.values())]
    return dict(spend=summary["spend"], table=table, series={"Total": spend, **daily}, status=status,
                complete=complete)
