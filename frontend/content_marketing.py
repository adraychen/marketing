import json
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from backend.metrics import ratio
from backend.organic_scope import FB_VIEW, NO_SPLIT, POLICY_VERSION, article_activity, organic_post, social_metrics
from frontend.organic_data import lifetime_observations
from frontend.client import call
from frontend.facebook_analytics import show_facebook_analytics
from frontend.utm import show_utm_builder
from frontend.views import table
from frontend.visibility import (
    facebook_changes, facebook_kind, search_queries, search_totals, seo_review,
    source_status,
)

SOURCE_LABELS = {
    "shopify": "Shopify articles", "facebook": "Facebook posts", "ga4": "Google Analytics",
    "ga4_traffic": "Google Analytics traffic sources",
    "search_console": "Search Console", "facebook_insights": "Facebook post insights",
    "facebook_page_insights": "Facebook Page insights",
    "search_console_inspection": "Search Console URL Inspection",
}
GA_LABELS = {
    "screenPageViews": "Article views", "activeUsers": "Daily active users", "sessions": "Landing sessions",
    "engagedSessions": "Engaged sessions", "ecommercePurchases": "Purchases", "purchaseRevenue": "Purchase revenue",
    "itemViewEvents": "Product view events", "addToCarts": "Add-to-cart events", "checkouts": "Checkout starts",
    "userEngagementDuration": "Engagement time in seconds", "engagementRate": "Engagement rate",
    "newUsers": "Daily new users",
}

def external_link(url, label):
    if url and urlsplit(url).scheme in {"http", "https"}:
        st.link_button(label, url)


def ga_report(title, rows, *, totals=True):
    st.markdown(f"**{title}**")
    if not rows:
        st.caption("No data returned for these dates.")
        return
    for (account, currency, timezone), entries in grouped(rows, "source_account", "currency", "timezone").items():
        st.caption(" · ".join(filter(None, (f"GA4 property {account}", timezone, currency))))
        keys = [key for key in GA_LABELS if key not in {"activeUsers", "newUsers", "engagementRate"}
                and any(key in row["metrics"] for row in entries)]
        if totals and keys:
            for column, key in zip(st.columns(len(keys)), keys):
                values = [row["metrics"].get(key) for row in entries]
                if any(value is None for value in values):
                    formatted = "Not available"
                else:
                    value = sum(values)
                    formatted = f"{value:,.2f} {currency or ''}".strip() if key == "purchaseRevenue" else f"{value:,.0f}"
                column.metric(GA_LABELS[key], formatted)
        table([{"Date": row["day"], **{GA_LABELS[key]: value for key, value in row["metrics"].items()}}
               for row in entries])


def grouped(rows, *keys):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[key] for key in keys)].append(row)
    return result


def search_report(daily):
    st.markdown("**Google organic search**")
    pages = [row for row in daily if row["report"] == "gsc_page"]
    if not pages:
        st.caption("No page-level search data returned for these dates.")
    for (account,), entries in grouped(pages, "source_account").items():
        st.caption(f"{account} · Search Console dates")
        metrics = search_totals(entries)
        cols = st.columns(4)
        cols[0].metric("Google search clicks", f"{metrics['clicks']:,}" if metrics["clicks"] is not None else "—")
        cols[1].metric("Impressions", f"{metrics['impressions']:,}" if metrics["impressions"] is not None else "—")
        cols[2].metric("CTR", f"{metrics['ctr']:.2%}" if metrics["ctr"] is not None else "—")
        cols[3].metric("Avg. position", f"{metrics['position']:.1f}" if metrics["position"] is not None else "—")
        chart = pd.DataFrame([{"Date": row["day"], "Clicks": row["metrics"].get("clicks"),
                               "Impressions": row["metrics"].get("impressions")} for row in entries]).dropna(axis=1, how="all")
        if len(chart.columns) > 1:
            st.line_chart(chart, x="Date")
    queries = search_queries(daily)
    if queries:
        st.caption("Top reported queries. Some queries are omitted and query totals may differ from page totals.")
        table(queries[:20])


def show_article(item, details):
    daily = article_activity(details["daily"])
    metadata = details.get("metadata", {})
    seo = seo_review(item, metadata)
    with st.expander("SEO and indexing", expanded=True):
        table([{**{key: metadata.get(key) for key in ("seo_title", "meta_description", "canonical_url",
                                                       "social_title", "social_description", "tags")},
                **{key: value for key, value in seo.items() if key not in {"indexing", "warnings"}}}])
        for warning in seo["warnings"]:
            st.warning(warning)
        indexing = seo["indexing"]
        if indexing:
            table([indexing])
        external_link(indexing.get("inspection_url") or indexing.get("manual_url")
                      or "https://search.google.com/search-console", "Open Search Console URL Inspection")
    ga_report("Organic article readership", [r for r in daily if r["traffic_scope"] == "article_views"])
    ga_report("Organic landing sessions", [r for r in daily if r["traffic_scope"] == "landing_sessions"])
    st.caption("GA4 organic channels only. Verified tagged outcomes are shown separately in the content table.")
    table([{"Date": r["day"], "Property": r["source_account"], **json.loads(r["segment"]), **r["metrics"],
            "Average engagement seconds per session": ratio(r["metrics"].get("userEngagementDuration"),
                                                             r["metrics"].get("sessions"))}
           for r in daily if r["report"] == "ga4_traffic"])
    search_report(daily)


def show_facebook(item, details):
    from frontend.organic_outcomes import LIMITATION, post_report
    rows = details["snapshots"]
    metadata = details.get("metadata", {})
    kind = facebook_kind(item, metadata)
    st.caption(f"Facebook Page content · {kind}")
    if metadata.get("message"):
        st.text(metadata["message"])
    external_link(metadata.get("media_reference"), "Open media preview")
    st.markdown(f"**Latest lifetime observation on or before {details['lifetime_as_of']}**" if details.get("lifetime_as_of")
                else "**Latest lifetime observation in this range**")
    metrics, diagnostics, _ = post_report(details, kind)
    table(metrics)
    st.caption("Unpartitioned reactions, comments, shares, clicks and unique viewers have no verified organic breakdown.")
    table(diagnostics)
    st.caption(LIMITATION)
    history = [organic_post(r) for r in rows]
    if len(history) > 1:
        st.caption("Organic lifetime observations. Interval changes are not daily activity.")
        table([{"Observed": r["observed_at"], "API": r.get("api_version"),
                "Organic media views": r["metrics"].get(FB_VIEW)} for r in history])
        table(facebook_changes(history))


def show_visibility_summary(route, items, dates=None, latest=False):
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    dates = dates or st.date_input("Visibility summary date range", (today - timedelta(days=29), today),
                                  max_value=today, key=f"visibility:{route}")
    if len(dates) != 2 or dates[1] - dates[0] > timedelta(days=365):
        return
    params = {"start": str(dates[0]), "end": str(dates[1])}
    key = f"content-summary:{route}"
    scope = (POLICY_VERSION, tuple(item["id"] for item in items), dates, latest)
    if st.button("Load visibility summary"):
        summary = []
        for item in items:
            details = call(f"{route}/items/{item['id']}", params=params)
            observations = lifetime_observations(details, dates[1], latest)
            current = max(observations, key=lambda r: str(r["observed_at"]), default={})
            value = social_metrics("facebook", current).get(FB_VIEW)
            summary.append({"Content": item["title"], "Published": item["published_at"], "URL": item["url"],
                            "Observed": current.get("observed_at"), "Organic media views": value,
                            "Availability": "Reported" if value is not None else NO_SPLIT})
        st.session_state[key] = scope, summary
    saved = st.session_state.get(key)
    if saved and saved[0] == scope:
        st.subheader("Facebook organic visibility")
        table(saved[1])


def show_content_marketing(base, source, dates=None, latest=False):
    facebook = source == 'facebook'
    st.title('Facebook Organic' if facebook else 'Shopify Blog')
    st.caption('Published Facebook posts, post performance, and Page analytics.' if facebook else
               'Published blog articles, website engagement, and organic search performance.')
    route = f"{base}/content"
    catalog = call(route)
    status = {item["source"]: item for item in catalog["sources"]}
    with st.expander("Source status", expanded=not catalog["items"]):
        table([{"Source": label, "Status": source_status(status.get(key)),
                "Last run": status.get(key, {}).get("finished_at"),
                "Last success": status.get(key, {}).get("last_success_at"),
                "Records": status.get(key, {}).get("records"), "Details": status.get(key, {}).get("message")}
               for key, label in SOURCE_LABELS.items()
               if key in ({'facebook', 'facebook_insights', 'facebook_page_insights', 'ga4_traffic'} if facebook else
                          {'shopify', 'ga4', 'ga4_traffic', 'search_console', 'search_console_inspection'})])
    channel_items = [item for item in catalog['items'] if item['source'] == source]
    campaign_ids = {slug for item in channel_items for slug in item['campaigns']}
    campaigns = {item['slug']: item['name'] for item in catalog['campaigns'] if item['slug'] in campaign_ids}
    if not facebook:
        from frontend.organic_summary import show_article_table
        articles, associations, builder = st.tabs(['Articles', 'Campaign links', 'UTM Link Builder'])
        with articles:
            show_article_table(route, channel_items, dates=dates)
        with associations:
            campaign = st.selectbox('Campaign associations', ['', *campaigns],
                                    format_func=lambda key: campaigns.get(key, 'Choose a campaign'),
                                    key=f'blog-associations:{base}')
            if campaign:
                links = call(f"{route}/campaigns/{campaign}/links")
                st.caption('Shared campaign associations, not attributed article results.')
                st.markdown('**Shopify products**')
                table(links['products'])
                st.markdown('**Related Google Ads campaigns**')
                table([{k: r.get(k) for k in ("resource", "name")} for r in links["ads"]])
        with builder:
            show_utm_builder(base, source, channel_items)
        return
    campaign = st.selectbox('Filter posts by campaign' if facebook else 'Filter articles by campaign', ['', *campaigns],
                            format_func=lambda key: campaigns.get(key, 'All Facebook posts' if facebook else 'All blog articles'),
                            key=f'organic-campaign:{base}:{source}')
    items = [item for item in channel_items if not campaign or campaign in item['campaigns']]
    tabs = ['Posts' if facebook else 'Articles', 'Post performance' if facebook else 'Article performance', 'Campaign links']
    if source == "facebook":
        tabs.append("Page analytics")
    tabs.append("UTM Link Builder")
    library, performance, associations, *additional = st.tabs(tabs)
    with library:
        table([{"Title": item["title"], "Source": SOURCE_LABELS[item["source"]], "Published": item["published_at"],
                "Status": "Published" if item["active"] else "No longer listed"} for item in items])
        if items:
            show_visibility_summary(route, items, dates=dates, latest=latest)
    with performance:
        if source == "shopify":
            from frontend.organic_summary import show_blog_details
            show_blog_details(base)
            st.subheader("Individual article performance")
        if not items:
            st.info("No items are linked to this campaign yet.")
        else:
            show_item_performance(route, items, dates=dates, latest=latest)
    if source == "facebook":
        with additional[0]:
            st.caption('Page analytics cover Facebook independently of the campaign filter above. The campaign filter applies to posts, post performance, campaign links, and related content in the link builder.')
            show_facebook_analytics(route, channel_items, dates=dates)
    with additional[-1]:
        show_utm_builder(base, source, items)
    with associations:
        st.caption('These are shared campaign associations, not attributed results for this channel.')
        if not campaign:
            st.info("Select a content campaign to see its product and Google Ads associations.")
        else:
            links = call(f"{route}/campaigns/{campaign}/links")
            st.markdown("**Shopify products**")
            table(links["products"])
            st.markdown("**Related Google Ads campaigns**")
            table([{k: r.get(k) for k in ("resource", "name")} for r in links["ads"]])


def show_item_performance(route, items, dates=None, latest=False):
    by_id = {item["id"]: item for item in items}
    source = items[0]['source']
    chosen = st.selectbox('Facebook post' if source == 'facebook' else 'Blog article', list(by_id),
                          format_func=lambda key: by_id[key]['title'], key=f'organic-item:{route}:{source}')
    item = by_id[chosen]
    external_link(item["url"], "Open published content")
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    dates = dates or st.date_input("Date range", (today - timedelta(days=29), today), max_value=today, key=f"content:{route}")
    if len(dates) != 2:
        return
    start, end = dates
    details = call(f"{route}/items/{chosen}", params={"start": start.isoformat(), "end": end.isoformat()})
    if item["source"] == "shopify":
        show_article(item, details)
    else:
        observations = lifetime_observations(details, end, latest)
        show_facebook(item, {**details, "snapshots": observations,
                             "lifetime_as_of": max((r["observed_at"] for r in observations), default=None)})
    if details["links"]:
        st.markdown("**Post links and campaign tags**")
        table([{"Article": row["article"], "Facebook post": row["post"], "Link": row["url"], **row["utm"]}
               for row in details["links"]])
