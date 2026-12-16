"""Headline organic metrics and the full blog report share the existing imports."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import streamlit as st
from backend.metrics import previous_period
from backend.organic_scope import FB_VIEW, article_activity, social_metrics
from frontend.client import call, APIError
from frontend.views import table


def blog_rows(base, start, end):
    rows = call(f"{base}/content/organic-summary", params={"start": str(start), "end": str(end)})["rows"]
    return [r for r in rows if r.get("scope") == "organic"]


def post_total(rows, fields):
    # Missing observations must not become zeros or misleading partial totals.
    if fields != (FB_VIEW,):
        return "—"
    values = [social_metrics("facebook", row).get(FB_VIEW) for row in rows]
    if not values or any(type(value) not in (int, float) for value in values):
        return "—"
    return f"{sum(values):,.0f}"


def article_row(item, daily):
    result = {"Title": item["title"], "Published": item.get("published_at")}
    daily = article_activity(daily)
    for label, report, scope, metric in (
        ("Organic article views", "ga4_traffic", "article_views", "screenPageViews"),
        ("Organic landing sessions", "ga4_traffic", "landing_sessions", "sessions"),
        ("Google search clicks", "gsc_page", None, "clicks"),
        ("Google search impressions", "gsc_page", None, "impressions"),
    ):
        rows = [r for r in daily if r["report"] == report and r["traffic_scope"] == scope]
        scopes = {(r["source_account"], r.get("currency"), r.get("timezone")) for r in rows}
        values = [r["metrics"].get(metric) for r in rows]
        result[label] = f"{sum(values):,.0f}" if len(scopes) == 1 and values and None not in values else "—"
    return result


def show_article_table(route, items, dates=None):
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    dates = dates or st.date_input("Article reporting dates", (today-timedelta(days=30), today-timedelta(days=1)),
                          max_value=today, key=f"article-table:{route}")
    if len(dates) != 2 or not 0 <= (dates[1]-dates[0]).days <= 365:
        return
    rows = []
    for item in items:
        try:
            details = call(f"{route}/items/{item['id']}", params={"start": str(dates[0]), "end": str(dates[1])})
            daily = details["daily"]
        except APIError:
            daily = []
            st.warning(f"Performance unavailable for {item['title']}.")
        rows.append(article_row(item, daily))
    table(rows)
    st.caption("All imported articles. Published timestamps use UTC; metrics cover reported dates in the selected period. "
               "— means unavailable or multiple reporting properties, not zero.")
    st.caption("Search Console measures organic search. GA4 views and landing sessions require an organic session channel.")


def show_blog_details(base):
    st.subheader("Shopify blog performance")
    st.caption("All blog articles, independent of the campaign filter. Views, landing sessions and search results are separate measurements.")
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    dates = st.date_input("Blog performance dates", (today-timedelta(days=30), today-timedelta(days=1)),
                          max_value=today, key=f"blog-summary:{base}")
    if len(dates) != 2 or dates[0] > dates[1] or (dates[1]-dates[0]).days > 365:
        return
    start, end = dates
    prior_start, prior_end = previous_period(start, end)
    rows = []
    for period, first, last in (("Selected", start, end), ("Previous", prior_start, prior_end)):
        try:
            entries = blog_rows(base, first, last)
        except APIError as exc:
            st.warning(f"{period} period · {exc}")
            continue
        rows.extend({"Period": period, "Start": str(first), "End": str(last),
                     "Source": "Search Console" if r["report"] == "gsc_page" else "GA4",
                     "Property": r["source_account"], "Currency": r["currency"],
                     "Article views": r["article_views"], "Article landing sessions": r["landing_sessions"],
                     "Google search clicks": r["search_clicks"], "Google search impressions": r["search_impressions"]} for r in entries)
    table(rows)
    st.caption("Only GA4 organic session channels and Search Console results are included.")
