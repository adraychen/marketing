import json
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from backend.metrics import ratio
from frontend.client import call
from frontend.facebook_analytics import show_facebook_analytics
from frontend.utm import show_utm_builder
from frontend.views import table
from frontend.visibility import (
    facebook_changes, facebook_kind, facebook_latest, prepublication_rows, search_queries, search_totals, seo_review,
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
META_LABELS = {
    "post_media_view": "Media views", "post_total_media_view_unique": "Unique media viewers",
    "post_clicks": "Post clicks", "reactions": "Reactions", "comments": "Comments", "shares": "Shares",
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
        cols[0].metric("Google search clicks", f"{metrics['clicks']:,}")
        cols[1].metric("Impressions", f"{metrics['impressions']:,}")
        cols[2].metric("CTR", f"{metrics['ctr']:.2%}" if metrics["ctr"] is not None else "—")
        cols[3].metric("Avg. position", f"{metrics['position']:.1f}" if metrics["position"] is not None else "—")
        st.line_chart(pd.DataFrame([{"Date": row["day"], "Clicks": row["metrics"]["clicks"],
                                     "Impressions": row["metrics"]["impressions"]} for row in entries]),
                      x="Date")
    queries = search_queries(daily)
    if queries:
        st.caption("Top reported queries. Some queries are omitted and query totals may differ from page totals.")
        table(queries[:20])


def show_article(item, details):
    daily = details["daily"]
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
    for row in prepublication_rows(item, daily):
        st.warning(f"GA4 reported {row['views']:g} views on {row['day']} before the recorded publication date "
                   f"{row['publication_date_in_ga4_timezone']} in {row['timezone']}.")
    ga_report("Article readership", [row for row in daily if row["report"] == "ga4_views"])
    st.caption("Active users are shown by day because a person can return on multiple days.")
    landing = [row for row in daily if row["report"] == "ga4_landing"]
    ga_report("Sessions that began on this article", landing)
    if not landing:
        for column, label in zip(st.columns(2), ("GA4 purchases in landing sessions", "GA4 revenue in landing sessions")):
            column.metric(label, "Not available")
    st.caption("Order-level article attribution is not available.")
    tagged = [row for row in daily if row["report"] == "ga4_facebook"]
    if not tagged:
        st.caption("No Facebook-tagged landing data returned for these dates.")
    for (segment,), entries in grouped(tagged, "segment").items():
        utm = json.loads(segment)
        ga_report("Facebook-tagged sessions", entries)
        st.text(" / ".join(utm.values()))
    st.caption("Purchases and revenue are measured for sessions that began on this article. Tagged reports can overlap.")
    st.markdown("**Article traffic by source and medium**")
    st.caption("Article views and sessions that began on the article are shown as separate traffic scopes.")
    table([{"Date": row["day"], "Property": row["source_account"], **json.loads(row["segment"]), **row["metrics"],
            "Average engagement seconds per session": ratio(row["metrics"].get("userEngagementDuration"),
                                                             row["metrics"].get("sessions"))}
           for row in daily if row["report"] == "ga4_traffic"])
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
    latest = facebook_latest(rows, kind)
    metrics, diagnostics, outcomes = post_report(details, kind)
    for group in ("Facebook visibility", "Facebook engagement"):
        st.markdown(f"**{group}**")
        table([row for row in metrics if row["group"] == group])
    table(diagnostics)
    st.markdown("**Website outcomes**")
    st.caption(LIMITATION)
    table(outcomes)
    if not outcomes:
        st.caption("Destination GA4 data unavailable for these dates. Run the content sync to collect it.")
    st.caption("Successful reminder signups: unavailable. A verified successful-submit event and form-specific reporting are required; clicks are not signups.")
    st.caption("Reach and impressions are unavailable in this import. Unique media viewers are shown separately.")
    if not rows:
        st.caption("No Facebook Insights observations for these dates.")
        return
    st.caption("Observed lifetime counts. Identical repeat observations on the same date are deduplicated. "
               "Unique viewers and lifetime counts should not be summed across dates.")
    table([{"Observed": row["observed_at"], "API": row["api_version"],
            **{label: row["metrics"].get(key) if isinstance(row["metrics"].get(key), (float, int)) else None
               for key, label in META_LABELS.items()}}
           for row in rows])
    st.markdown("**Changes between observations**")
    st.caption("Interval changes are not exact daily performance. Decreases may be corrections.")
    table(facebook_changes(rows))
    for key, label in (("post_media_view", "media views"), ("post_clicks_by_type", "clicks")):
        for row in reversed(rows):
            metric = row["metrics"].get(key)
            if isinstance(metric, dict) and metric:
                st.caption(f"Latest available Meta breakdown for {label} · {row['observed_day']}")
                table([{"Meta category": category, "Value": value} for category, value in metric.items()])
                break


def show_visibility_summary(route, items, dates=None):
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    dates = dates or st.date_input("Visibility summary date range", (today - timedelta(days=29), today),
                          max_value=today, key=f"visibility:{route}")
    if len(dates) != 2 or dates[1] - dates[0] > timedelta(days=365):
        return
    params = {"start": str(dates[0]), "end": str(dates[1])}
    key = f"content-summary:{route}"
    scope = (tuple(item["id"] for item in items), dates)
    if st.button("Load visibility summary"):
        st.session_state[key] = scope, [(item, call(f"{route}/items/{item['id']}", params=params)) for item in items]
    saved = st.session_state.get(key)
    if not saved or saved[0] != scope:
        return
    articles, facebook = [], []
    for item, details in saved[1]:
        metadata = details.get("metadata", {})
        if item["source"] == "shopify":
            daily = details["daily"]
            for (source,), rows in grouped([row for row in daily if row["report"] == "ga4_views"],
                                           "source_account").items():
                articles.append({"source": "GA4", "property": source, "article": item["title"],
                                 "views": sum(row["metrics"]["screenPageViews"] for row in rows)})
            pages = [row for row in daily if row["report"] == "gsc_page"]
            for (source,), rows in grouped(pages, "source_account").items():
                articles.append({"source": "Search Console", "property": source,
                                 "article": item["title"], **search_totals(rows)})
            articles.append({"source": "Coverage", "article": item["title"], "missing_analytics": not daily,
                             "indexing": (metadata.get("indexing") or {}).get("status", "Unavailable")})
        else:
            kind = facebook_kind(item, metadata)
            latest = facebook_latest(details["snapshots"], kind)
            facebook.append({"content": item["title"], "type": kind,
                             "published_at": item["published_at"], "url": item["url"],
                             **{field: latest[field] for field in ("observed_at", "post_media_view",
                                                                   "post_total_media_view_unique", "reactions",
                                                                   "comments", "shares", "post_clicks", "link_clicks")},
                             **{field: latest.get(field) for field in ("total_video_views", "total_video_view_total_time",
                                                                      "total_video_avg_time_watched")},
                             "views_unavailable": latest["post_media_view"] is None})
    if articles:
        st.subheader("Shopify visibility summary")
        table(articles)
    coverage_rows = [row for row in articles if row["source"] == "Coverage"]
    st.caption(f"{sum(row['indexing'] == 'Indexed' for row in coverage_rows)} verified indexed · "
               f"{sum(row['missing_analytics'] for row in coverage_rows)} articles without analytics rows")
    for (source, prop), rows in grouped([row for row in articles if row["source"] != "Coverage"],
                                        "source", "property").items():
        if source == "GA4":
            st.metric(f"Article views · {prop}", f"{sum(row['views'] for row in rows):,}")
        else:
            impressions = sum(row["impressions"] for row in rows)
            clicks = sum(row["clicks"] for row in rows)
            columns = st.columns(3)
            columns[0].metric(f"Google search impressions · {prop}", f"{impressions:,}")
            columns[1].metric("Google search clicks", f"{clicks:,}")
            columns[2].metric("Search CTR", f"{clicks / impressions:.2%}" if impressions else "—")
    if not facebook:
        return
    st.subheader("Facebook visibility summary")
    st.caption(f"{len(facebook)} items · {sum(row['type'] == 'reel' for row in facebook)} identified reels · "
               f"{sum(row['views_unavailable'] for row in facebook)} without reported media views. "
               "Values are the latest lifetime observations in the range, shown per item.")
    table(facebook)


def show_content_marketing(base, source, dates=None):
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
                table(links['ads'])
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
            show_visibility_summary(route, items, dates=dates)
    with performance:
        if source == "shopify":
            from frontend.organic_summary import show_blog_details
            show_blog_details(base)
            st.subheader("Individual article performance")
        if not items:
            st.info("No items are linked to this campaign yet.")
        else:
            show_item_performance(route, items, dates=dates)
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
            table(links["ads"])


def show_item_performance(route, items, dates=None):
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
        show_facebook(item, details)
    if item["source"] == "facebook":
        tagged_landing = details.get("tagged_landing", [])
        if tagged_landing:
            ga_report("GA4 sessions on article links unique to this post", tagged_landing)
            st.caption("Purchases and revenue are from those tagged sessions. Shopify order attribution is unavailable.")
        else:
            for column, label in zip(st.columns(3), ("Tagged website sessions", "GA4 purchases", "GA4 purchase revenue")):
                column.metric(label, "Not available")
            st.caption("Per-post outcomes require reported GA4 data and a content-specific link unique to this post.")
    if details["links"]:
        st.markdown("**Post links and campaign tags**")
        table([{"Article": row["article"], "Facebook post": row["post"], "Link": row["url"], **row["utm"]}
               for row in details["links"]])
