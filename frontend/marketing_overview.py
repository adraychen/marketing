from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from backend.metrics import previous_period, ratio, summarize
from frontend.client import APIError, call
from frontend.commerce import show_commerce
from frontend.meta_ads import load_report as load_meta_report, totals as meta_totals, platform_summary
from frontend.views import coverage, number, period_rows, table


def google_rows(base, start, end):
    prior_start, prior_end = previous_period(start, end)
    for account in call(f"{base}/accounts"):
        row = {"Platform": "Google Ads", "Account": account["name"], "Currency": account["currency"]}
        try:
            report = call(f"{base}/accounts/{account['id']}/report", params={"start": str(start), "end": str(end)})
        except APIError as exc:
            yield {**row, "Status": str(exc)}
            continue
        current = period_rows(report, "campaigns", start, end)
        previous = period_rows(report, "campaigns", prior_start, prior_end)
        complete = coverage(account, start, end)
        currency = account["currency"]
        totals = summarize(current, currency) if current or complete else {}
        prior = summarize(previous, currency) if coverage(account, prior_start, prior_end) else {}
        yield {**row, "Status": "Imported" if complete else "Partial coverage" if current else "No imported data",
               "Spend": totals.get("spend"), "Previous spend": prior.get("spend"),
               "Impressions": totals.get("impressions"), "Clicks": totals.get("clicks"),
               "Previous clicks": prior.get("clicks"), "Google Ads conversions": totals.get("conversions"),
               "Google Ads conversion value": totals.get("value"), "Google Ads ROAS": totals.get("roas")}


def budget_check(row, conversions, value, target, minimum):
    if row.get("Status") != "Imported":
        return "Check coverage"
    if row.get("Platform") in ("Google Ads", "ChatGPT Ads"):
        return "Verify sales attribution and goal value"
    if row.get("Purchase coverage", "Reported total") != "Reported total" or row.get("Value coverage", "Reported total") != "Reported total":
        return "Incomplete purchase reporting"
    roas = ratio(value, row.get("Spend"))
    if roas is None or conversions is None:
        return "Insufficient data"
    if conversions < minimum:
        return "Below sample minimum"
    if roas < target:
        return "Below target · review creative and landing page"
    return "Meets target · test a small budget increase"


def show_paid_summary(rows, meta_platform_rows=None, *, budget=False):
    """Compact delivery and platform-attributed conversion summary."""
    cards = []
    for currency in sorted({r["Currency"] for r in rows if r.get("Spend") is not None}):
        spend = sum(r["Spend"] for r in rows if r.get("Currency") == currency and r.get("Spend") is not None)
        cards.append((f"Reported spend · {currency}", number(spend, "money", currency)))
    if not cards:
        cards.append(("Reported spend", "Not available"))
    for key in ("Impressions", "Clicks"):
        values = [r[key] for r in rows if r.get(key) is not None]
        cards.append((f"Reported {key.lower()}", f"{sum(values):,.0f}" if values else "Not available"))
    columns = st.columns(min(3, len(cards)))
    for index, (label, value) in enumerate(cards):
        columns[index % len(columns)].metric(label, value)

    if meta_platform_rows is not None:
        rows = [item for row in rows for item in (meta_platform_rows if row['Platform'] == 'Meta Ads' else [row])]
    counts = {platform: sum(r["Platform"] == platform for r in rows) for platform in {r["Platform"] for r in rows}}
    statuses = {"Imported": "Available", "Partial coverage": "Partial period", "Stale import": "Needs refresh",
                "Definition conflict": "Attribution/currency conflict",
                "No account connected": "Not connected", "Not connected": "Not connected",
                "No successful paid import yet": "Not synced", "No successful import yet": "Not synced",
                "Report on demand": "Load in Paid Advertising"}
    target = None
    if budget:
        with st.expander("Check spend against a sales target"):
            st.caption("Use your margin to choose a target. The purchase minimum is a screening rule. Verify attribution and profit before changing spend.")
            left, right = st.columns(2)
            target = left.number_input("Target revenue per dollar spent", min_value=0.01, value=None)
            minimum = right.number_input("Minimum reported purchases", min_value=1, value=10)
    summary = []
    for row in rows:
        label = row["Platform"]
        if counts[label] > 1:
            label += " · " + (row.get("Account") or "Unknown account")
        currency = row.get("Currency", "")
        conversion_key = {"Google Ads": "Google Ads conversions", "Meta Ads": "Meta website purchases",
                          "ChatGPT Ads": "ChatGPT goal conversions", "Reddit Ads": "Reddit purchases"}.get(row["Platform"])
        conversions = row.get(conversion_key)
        if 'Meta website purchases' in row:
            conversions = row['Meta website purchases']
        value = next((row[k] for k in ("Google Ads conversion value", "Meta website purchase value",
                     "Purchase value", "ChatGPT attributed sales", "Reddit purchase value") if k in row), None)
        purchase_partial = row.get("Purchase coverage") == "Reported subtotal"
        value_partial = row.get("Value coverage") == "Reported subtotal"
        cpm = ratio(row.get("Spend"), row.get("Impressions"))
        check = {"Budget review": budget_check(row, conversions, value, target, minimum)} if target is not None else {}
        summary.append({"Platform": label, **check,
                        "Spend": number(row.get("Spend"), "money", currency),
                        "Impressions": f"{row['Impressions']:,.0f}" if row.get("Impressions") is not None else "—",
                        "Clicks": f"{row['Clicks']:,.0f}" if row.get("Clicks") is not None else "—",
                        "CTR": number(ratio(row.get("Clicks"), row.get("Impressions")), "percent", currency),
                        "Avg. CPC": number(ratio(row.get("Spend"), row.get("Clicks")), "money", currency),
                        "Conversions": f"{conversions:,.2f}".rstrip("0").rstrip(".") if conversions is not None else "—",
                        "Purchase coverage": row.get("Purchase coverage"),
                        "Value coverage": row.get("Value coverage"),
                        "Cost per conversion": None if purchase_partial else number(ratio(row.get("Spend"), conversions), "money", currency),
                        "CPM": number(cpm * 1000 if cpm is not None else None, "money", currency),
                        "Conversion value": number(value, "money", currency),
                        "ROAS": None if value_partial else number(ratio(value, row.get("Spend")), "multiple", currency),
                        "Data status": statuses.get(row.get("Status"), "Unavailable")})
    table(summary)
    st.caption("Compare cost per result and return only for matching goals, attribution windows and currency. Meta uses website purchases. Google and ChatGPT can include other goals. Reddit uses attributed purchases.")
    st.caption("Combined spend uses the Meta account total once. Reported subtotals include known purchases. Missing rows leave related ratios and budget recommendations unavailable.")
    if any(row.get("Status") != "Imported" for row in rows):
        with st.expander("Data availability"):
            table([{"Platform": row["Platform"], "Account": row.get("Account"), "Status": row.get("Status")}
                   for row in rows if row.get("Status") != "Imported"])


def show_marketing_overview(base, mode, *, paid_only=False):
    st.title("All Paid" if paid_only else "Marketing Performance")
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    dates = st.date_input("Reporting dates", (today - timedelta(days=30), today - timedelta(days=1)),
                          max_value=today - timedelta(days=1), key=f"overview-dates:{base}:{paid_only}")
    if len(dates) != 2:
        st.info("Select a start and end date.")
        return
    start, end = dates
    if end - start > timedelta(days=365):
        st.info("Choose a range of up to 366 days.")
        return
    prior_start, prior_end = previous_period(start, end)
    st.caption(f"{start} to {end} · Previous period {prior_start} to {prior_end}. "
               "Google Ads dates follow each account's reporting time zone.")
    if not paid_only:
        commerce_data = show_commerce(base, start, end, prior_start, prior_end)
    else:
        from frontend.commerce import load_commerce
        commerce_data = load_commerce(base, start, end)
    meta = {}

    st.subheader("Paid advertising")
    rows = list(google_rows(base, start, end))
    meta_platform_rows = None
    if not rows:
        rows.append({"Platform": "Google Ads", "Status": "No account connected"})
    try:
        meta = load_meta_report(base,start,end)
        meta_platform_rows = platform_summary(meta)
        if meta["account"]:
            account = meta["account"]
            metrics = meta_totals(meta)
            prior = meta_totals(load_meta_report(base,prior_start,prior_end))
            rows.append({"Platform":"Meta Ads", "Account":account["data"]["name"],
                         "Currency":account["data"]["currency"],
                         "Status":"Stale import" if meta["stale"] else "Imported" if meta["coverage"] else "Partial coverage",
                         "Spend":metrics["spend"],"Previous spend":prior["spend"],
                         "Impressions":metrics["impressions"],"Clicks":metrics["clicks"],
                         "Previous clicks":prior["clicks"],"Meta website purchases":metrics["website_purchases"],
                         "Meta website purchase value":metrics["website_purchase_value"],"Meta website ROAS":metrics["website_roas"]})
        else:
            rows.append({"Platform":"Meta Ads","Status":"No successful paid import yet"})
    except APIError as exc:
        rows.append({"Platform":"Meta Ads","Status":str(exc)})
    if mode == "live":
        try:
            tiktok = call(f"{base}/tiktok-ads/status")["configured"]
        except APIError:
            rows.append({"Platform": "TikTok Ads", "Status": "Connection status unavailable"})
        else:
            rows.append({"Platform": "TikTok Ads", "Status": "Report on demand" if tiktok else "Not connected"})
    try:
        from frontend.chatgpt_ads import load as load_chatgpt, totals as chatgpt_totals
        data = load_chatgpt(base, start, end)
        if data["account"]:
            values = chatgpt_totals(data["daily"])
            rows.append({"Platform": "ChatGPT Ads", "Account": data["account"].get("name"),
                         "Currency": data["account"]["currency_code"],
                         "Status": "Stale import" if data["stale"] else "Imported" if data["coverage"] else "Partial coverage",
                         "Spend": values["spend"], "Impressions": values["impressions"], "Clicks": values["clicks"],
                         "ChatGPT goal conversions": values["conversions"], "ChatGPT attributed sales": values["order_created_attributed_sales"]})
        else:
            rows.append({"Platform": "ChatGPT Ads", "Status": "No successful import yet"})
    except APIError:
        rows.append({"Platform": "ChatGPT Ads", "Status": "Not connected or migration needed"})
    try:
        from frontend.reddit_ads import load as load_reddit, summary_rows as reddit_summary
        reddit = reddit_summary(load_reddit(base, start, end))
        rows.extend(reddit or [{"Platform": "Reddit Ads", "Status": "Not connected"}])
    except APIError:
        rows.append({"Platform": "Reddit Ads", "Status": "Not connected or migration needed"})
    show_paid_summary(rows, meta_platform_rows, budget=paid_only)
    from frontend.organic_conversions import paid_evidence
    evidence = paid_evidence(meta, commerce_data, start, end)
    if evidence:
        with st.expander("Check Meta purchases against website tags"):
            st.caption("Each source credits purchases independently. Website tags can name a different platform from the ad placement. Do not add these rows together. Shopify dates show the first order for each tag group.")
            table(evidence, download_name=f"paid-attribution-{start}-{end}.csv")
    if paid_only:
        return

    st.subheader("Organic marketing")
    try:
        catalog = call(f"{base}/content")
    except APIError as exc:
        st.warning(str(exc))
        return
    from frontend.organic_summary import show_overview
    show_overview(base, catalog, start, end, commerce_data)
