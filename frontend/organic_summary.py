"""Headline organic metrics and the full blog report share the existing imports."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import streamlit as st
from backend.metrics import previous_period
from backend.organic_scope import FB_VIEW, article_activity, social_metrics, local_day
from frontend.client import call, APIError
from frontend.views import table


def blog_rows(base, start, end):
    rows = call(f"{base}/content/organic-summary", params={"start": str(start), "end": str(end)})["rows"]
    return [r for r in rows if r.get("scope") == "organic"]


def headline(rows, report, field):
    matches = [row for row in rows if row["report"] == report and
               (report == "gsc_page" or row.get("traffic_scope") == field)]
    # Different GA4/GSC properties may measure the same traffic. Never add them.
    if len(matches) != 1 or matches[0].get(field) is None:
        return "—"
    return f"{matches[0][field]:,.0f}"


def post_total(rows, fields):
    # Missing observations must not become zeros or misleading partial totals.
    if fields != (FB_VIEW,):
        return "—"
    values = [social_metrics("facebook", row).get(FB_VIEW) for row in rows]
    if not values or any(type(value) not in (int, float) for value in values):
        return "—"
    return f"{sum(values):,.0f}"


def show_overview(base, catalog, start, end, commerce_data=None):
    runs = {row["source"]: row for row in catalog["sources"]}

    def published(source):
        items = [r for r in catalog["items"] if r["source"] == source and r.get("published_at")]
        count = sum(start <= d <= end for r in items if (d := local_day(r["published_at"])))
        return f"{count:,}" if items or runs.get(source, {}).get("status") == "succeeded" else "—"

    try:
        blog = blog_rows(base, start, end)
        blog_status = "Reported data" if blog else "No reported data"
    except APIError:
        blog, blog_status = [], "Unavailable"
    st.markdown("#### Shopify Blog")
    table([{"Articles published": published("shopify"),
            "Organic article views": headline(blog, "ga4_traffic", "article_views"),
            "Organic landing sessions": headline(blog, "ga4_traffic", "landing_sessions"),
            "Google search impressions": headline(blog, "gsc_page", "search_impressions"),
            "Google search clicks": headline(blog, "gsc_page", "search_clicks"),
            "Data status": blog_status}])
    st.caption("GA4 organic article views and landing sessions, Search Console search impressions and clicks. "
               "Metrics cover reported dates in the selected period. Published counts use Toronto dates. "
               "— means unavailable or multiple reporting properties. Article details are under Organic Marketing → Shopify Blog.")

    st.markdown("#### Posts and Reels published")
    from frontend.organic_conversions import outcomes
    table([{"Platform": name, "Content published": published(name.lower()), **outcomes(commerce_data or {}, name)}
           for name in ("Facebook", "Instagram")], download_name=f"organic-social-{start}-{end}.csv")
    st.caption("Tagged purchases use the selected dates. GA4 and Shopify may count the same sale. No matched tags means attribution is unknown.")
    st.caption("See Reports & AI Insights → Content performance for verified organic lifetime observations.")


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
