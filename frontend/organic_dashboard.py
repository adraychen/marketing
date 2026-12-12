"""Organic reporting using existing content and Facebook Page endpoints."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import plotly.graph_objects as go
import streamlit as st

from backend.metrics import previous_period
from frontend.client import APIError, call
from frontend.meta_daily_charts import COLORS
from frontend.organic_data import PLATFORMS, comparable, content_rows, days, engagement_rate, lifetime_observations, metrics, publication_items, published, scoped_items, total
from frontend.views import table


def figure(values, label, start, end):
    prior_start, prior_end = previous_period(start, end)
    fig = go.Figure()
    for index, (name, first, last) in enumerate((("Selected period", start, end), ("Previous period", prior_start, prior_end))):
        original = days(first, last)
        fig.add_trace(go.Scatter(x=days(start, end), y=[values.get(d) for d in original], customdata=original,
                                 name=name, mode="lines+markers", connectgaps=False,
                                 line=dict(color=COLORS[index], width=2, dash="dash" if index else "solid"),
                                 hovertemplate="%{customdata}<br>%{y}<extra>%{fullData.name}</extra>"))
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=25, b=10), template="plotly_white",
                      hovermode="x unified", yaxis_title=label, legend=dict(orientation="h", y=-.25))
    fig.update_xaxes(type="date", range=[start, end + timedelta(days=1)])
    if "rate" in label:
        fig.update_yaxes(tickformat=".1%")
    return fig


def cards(values, start, end, allow_comparison=True):
    prior_start, prior_end = previous_period(start, end)
    available = [(k, v) for k, v in values.items() if total(v, start, end) is not None and "all traffic" not in k
                 and "all article" not in k]
    if not available:
        st.info("No supported daily activity for this selection. Lifetime observations remain in content details.")
    for offset in range(0, len(available), 3):
        for col, (label, series) in zip(st.columns(3), available[offset:offset + 3]):
            if "rate" in label:
                rate = engagement_rate(values, start, end)
                value = f"{rate:.1%}" if rate is not None else "—"
                delta = None
            else:
                value = f"{total(series, start, end):,.0f}"
                delta = comparable(series, series, start, end, prior_start, prior_end) if allow_comparison or label.startswith("Facebook organic") else None
            col.metric(label, value, delta)


def show(base):
    st.title("Organic Advertising")
    platform = st.radio("Organic platform", ["All Organic", *PLATFORMS], horizontal=True, key=f"organic-platform:{base}")
    tools_key = f"organic-tools:{base}:{platform}"
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    end = today - timedelta(days=1)
    period = st.radio("Date range", ("7 days", "30 days", "90 days", "Custom"), index=1,
                      horizontal=True, key=f"organic-range:{base}")
    if period == "Custom":
        dates = st.date_input("Start and end", (end - timedelta(days=29), end), max_value=today,
                              key=f"organic-dates:{base}")
        if len(dates) != 2:
            st.info("Select a start and end date.")
            return
        start, end = dates
    else:
        start = end - timedelta(days=int(period.split()[0]) - 1)
    if start > end or (end - start).days > 365:
        st.info("Choose an ordered range of up to 366 days.")
        return
    prior_start, prior_end = previous_period(start, end)
    st.caption(f"{start} to {end} · Previous period {prior_start} to {prior_end}. Activity uses source reporting dates; publication counts use UTC.")
    route = f"{base}/content"
    catalog = call(route)
    if platform == "Instagram":
        if st.button("Sync Instagram posts and Reels", key=f"instagram-sync:{base}"):
            try:
                response = call(f"{route}/sync", method="POST", params={"source": "instagram"}, timeout=3600)
                if response.get("status") != "completed":
                    st.warning("Instagram sync needs attention. See source status and measurement availability below.")
                else:
                    st.success("Instagram sync completed.")
                catalog = call(route)
            except APIError as exc:
                st.error(str(exc))
    items = scoped_items(catalog["items"], platform)
    details, errors = {}, {}
    page = {"page": [], "availability": [], "manual": [], "pages": []}
    # Separate requests keep each period within the existing API's 366-day limit.
    with st.spinner("Loading organic performance…"):
        for item in items:
            merged = {}
            try:
                for first, last in ((prior_start, prior_end), (start, end)):
                    response = call(f"{route}/items/{item['id']}", params={"start": str(first), "end": str(last)})
                    for key, value in response.items():
                        merged[key] = merged.get(key, []) + value if isinstance(value, list) else value
                details[item["id"]] = merged
            except APIError as exc:
                errors[item["id"]] = str(exc)
        if platform in ("All Organic", "Facebook"):
            try:
                for first, last in ((prior_start, prior_end), (start, end)):
                    response = call(f"{route}/facebook-analytics", params={"start": str(first), "end": str(last)})
                    page["page"].extend(response["page"])
                    page["availability"] = response["availability"]
            except APIError as exc:
                errors["Facebook Page"] = str(exc)
    if platform == "Instagram":
        from frontend.instagram_report import account, campaigns, reposts
        account(route, start, end)
        campaigns(route, start, end)
        st.subheader("Original posts and Reels")
        if not items:
            st.info("No original posts or Reels in the catalog. Check source status below for the last sync.")
    else:
        st.subheader("Organic Performance")
        platforms = list(PLATFORMS) if platform == "All Organic" else [platform]
        platform_rows, platform_metrics = [], {}
        for name in platforms:
            subset = scoped_items(items, name)
            values = metrics(subset, details, page if name == "Facebook" else None)
            platform_metrics[name] = values
            fb = name == "Facebook"
            visibility = "Facebook organic 3-second video views" if fb else "Google organic search impressions"
            sessions = "Facebook uniquely tagged landing sessions" if fb else "Organic article landing sessions"
            value = lambda label: total(values.get(label, {}), start, end)
            count = published(items, catalog["sources"], name, start, end)
            row = {"Platform": name, "Content published": count, "Views / Impressions": value(visibility),
                   "Visibility definition": visibility if name in ("Facebook", "Shopify Blog") else "Unavailable",
                   "Reach": None, "Engagements": value("Organic article engaged sessions"),
                   "Engagement definition": "GA4 organic engaged landing sessions" if name == "Shopify Blog" else "Period interactions unavailable",
                   "Engagement rate": engagement_rate(values, start, end),
                   "Link clicks": value("Google organic search clicks"), "Website sessions": value(sessions),
                   "Conversions": value("GA4 purchases · Facebook unique tags"),
                   "Data status": "Error" if any(i["id"] in errors for i in subset) or fb and "Facebook Page" in errors
                   else "Partial" if count is not None or any(value(k) is not None for k in values) else "Unavailable"}
            platform_rows.append(row)
        # Never combine different visibility definitions or overlapping attribution scopes.
        columns = st.columns(3)
        for index, (label, field) in enumerate((("Content Published", "Content published"), ("Views / Impressions", "Views / Impressions"),
                                               ("Engagements", "Engagements"), ("Link Clicks", "Link clicks"),
                                               ("Website Sessions", "Website sessions"), ("Conversions / Orders", "Conversions"))):
            reported = [r[field] for r in platform_rows if r[field] is not None]
            number = sum(reported) if field == "Content published" and reported else reported[0] if len(reported) == 1 else None
            contributing = [r["Platform"] for r in platform_rows if r[field] is not None]
            scope = ", ".join(contributing) or "No reported data"
            delta = None
            if len(contributing) == 1 and field in {"Views / Impressions", "Engagements", "Link clicks", "Website sessions", "Conversions"}:
                name = contributing[0]
                metric = {"Views / Impressions": "Facebook organic 3-second video views" if name == "Facebook" else "Google organic search impressions",
                          "Link clicks": "Google organic search clicks",
                          "Engagements": "Organic article engaged sessions",
                          "Website sessions": "Facebook uniquely tagged landing sessions" if name == "Facebook" else "Organic article landing sessions",
                          "Conversions": "GA4 purchases · Facebook unique tags"}[field]
                series = platform_metrics[name].get(metric, {})
                if len(scoped_items(items, name)) == 1 or metric.startswith("Facebook organic"):
                    delta = comparable(series, series, start, end, prior_start, prior_end)
            columns[index % 3].metric(label, f"{number:,.0f}" if number is not None else "—", delta,
                                      help=f"Reported scope: {scope}. See platform rows for metric definitions. Incompatible totals are not combined.")
        table(platform_rows, download_name=f"organic-platforms-{platform}-{start}-{end}.csv")
        st.caption("Partial means some metrics, dates, or content coverage are unavailable. Values total reported activity only. "
                   "All Organic does not add video views to search impressions, or potentially overlapping sessions and conversions. "
                   "Reach is never summed. — means unavailable, not zero.")
        st.caption("Blog link clicks are Google organic search clicks. Facebook sessions and purchases require unique organic UTM links. "
                   "Blog sessions use GA4 organic channel groups. GA4 purchases are not Shopify orders. "
                   "GA4 engagement rate = organic engaged landing sessions / organic landing sessions; it is not social interaction rate.")
        st.subheader("Performance Overview")
    publication = st.radio("Content publication", ("Published during selected dates", "All publication dates"),
                           index=0, horizontal=True, key=f"organic-publication:{base}")
    content_items = publication_items(items, start, end, publication == "Published during selected dates")
    st.caption("Publication filter uses UTC and applies to the content selector, content table and CSV. "
               "The platform summary above remains selected-period activity. Missing publication dates are excluded from the recent-content filter.")
    lookup = {i["id"]: i for i in content_items}
    selection_key = f"organic-content:{base}:{platform}"
    if st.session_state.get(selection_key) is not None and st.session_state.get(selection_key) not in lookup:
        st.session_state[selection_key] = None
    selected = st.selectbox("Organic content", [None, *lookup], key=f"organic-content:{base}:{platform}",
                            format_func=lambda key: "All content" if key is None else f"{lookup[key]['title']} · {key}")
    selected_items = scoped_items(content_items, platform, selected)
    values = metrics(selected_items, details, page if selected is None and platform in ("All Organic", "Facebook") else None)
    if platform == "Instagram":
        st.caption("The publication filter applies only to original content.")
    else:
        cards(values, start, end, allow_comparison=len(selected_items) == 1)
        st.caption("Comparisons require observations on every day of both periods. Missing dates remain gaps. "
                   "Facebook Page metrics apply only to All content; post lifetime totals are excluded from period KPIs.")
        st.subheader("Content Performance")
    mode = st.radio("Content performance basis", ("Lifetime Performance", "Selected Period Performance"),
                    index=0, horizontal=True, key=f"organic-basis:{base}")
    table(content_rows(selected_items, details, start, end, errors, mode),
          download_name=f"organic-content-{platform}-{selected or 'all'}-{mode.replace(' ', '-')}-{publication.replace(' ', '-')}-{start}-{end}.csv")
    st.caption("Lifetime Performance uses the latest Facebook or Instagram observation on or before the end date. "
               "The observation date shows freshness. Lifetime media views may include paid distribution. "
               "Website outcomes, blog metrics, overview cards and daily charts use the selected period in both modes. "
               "Missing metrics remain blank; reported zero values remain zero. Plays and media views are separate measurements.")
    if selected is not None and selected in details and not st.session_state.get(tools_key, False):
        from frontend.content_marketing import external_link, show_article, show_facebook
        external_link(lookup[selected].get("url"), "Open published content")
        with st.expander("Content details and lifetime observations"):
            data = details[selected]
            current = {**data, "daily": [r for r in data.get("daily", []) if str(start) <= str(r["day"]) <= str(end)],
                       "snapshots": [r for r in data.get("snapshots", []) if str(start) <= str(r["observed_day"]) <= str(end)]}
            if mode == "Lifetime Performance" and lookup[selected]["source"] == "facebook":
                current["snapshots"] = lifetime_observations(data, end)
                current["lifetime_as_of"] = str(end)
            if lookup[selected]["source"] == "instagram":
                table(content_rows([lookup[selected]], details, start, end, errors, mode),
                      download_name=f"instagram-detail-{selected}-{mode}-{end}.csv")
                observed = max(lifetime_observations(data, end), key=lambda r: str(r["observed_at"]), default={})
                table([{"Metric": k, "Availability": v} for k, v in observed.get("metrics", {}).get("availability", {}).items()],
                      download_name=f"instagram-availability-{selected}-{end}.csv")
            else:
                (show_article if lookup[selected]["source"] == "shopify" else show_facebook)(lookup[selected], current)
    if platform == "Instagram":
        reposts(route, start, end)
    else:
        st.subheader("Performance Over Time")
        chart_metrics = [(k, v) for k, v in values.items() if any(v.get(d) is not None for d in days(prior_start, end))
                         and "all traffic" not in k and "all article" not in k]
        for offset in range(0, len(chart_metrics), 2):
            for col, (label, series) in zip(st.columns(2), chart_metrics[offset:offset + 2]):
                with col:
                    st.write(label)
                    st.plotly_chart(figure(series, label, start, end), width="stretch", key=f"organic-chart:{label}",
                                    config={"displayModeBar": True, "toImageButtonOptions": {"filename": f"organic-{label}"}})
        if not chart_metrics:
            st.info("No daily series are available for this selection.")
        st.caption("Previous period is aligned by day; hover shows its original date. Net follows are Page-wide, not attributable exclusively to unpaid distribution.")
        with st.expander("Download daily activity"):
            table([{"Date": day, "Period": "Selected" if str(start) <= day <= str(end) else "Previous",
                    **{label: series.get(day) for label, series in chart_metrics}} for day in days(prior_start, end)]
                  if chart_metrics else [], download_name=f"organic-daily-{platform}-{selected or 'all'}-{start}-{end}.csv")
        with st.expander("Website context · may include paid traffic"):
            st.caption("All-source GA4 blog activity is contextual and excluded from organic headline totals.")
            table([{"Metric": k, "Reported value": total(v, start, end)} for k, v in values.items()
                   if "all traffic" in k or "all article" in k], download_name=f"organic-context-{platform}-{selected or 'all'}-{start}-{end}.csv")
    with st.expander("Source status and measurement availability"):
        relevant_sources = set()
        if platform in ("All Organic", "Facebook"):
            relevant_sources.update({"facebook", "facebook_insights", "facebook_page_insights", "ga4_traffic"})
        if platform in ("All Organic", "Shopify Blog"):
            relevant_sources.update({"shopify", "ga4", "ga4_traffic", "search_console", "search_console_inspection"})
        if platform in ("All Organic", "Instagram"):
            relevant_sources.update({"instagram", "instagram_insights"})
        table([r for r in catalog["sources"] if r["source"] in relevant_sources],
              download_name=f"organic-sources-{platform}.csv")
        for key, message in errors.items():
            st.warning(f"{lookup.get(key, {}).get('title', key)}: {message}")
        st.caption("Instagram requires an authorized professional account; Reddit organic imports are not connected. Paid placement metrics are separate from organic content. "
                   "Facebook post reach, daily interactions and daily outbound clicks are unavailable in the current import. "
                   "No lifetime differences or estimates are substituted. Existing API availability and manual observations remain in the tools below.")
    if platform in ("All Organic", "Facebook", "Shopify Blog"):
        if st.checkbox("Open existing content tools", key=tools_key):
            from frontend.content_marketing import show_content_marketing
            tool_source = platform
            if platform == "All Organic":
                tool_source = st.radio("Content tools platform", ["Facebook", "Shopify Blog"], horizontal=True)
            show_content_marketing(base, PLATFORMS[tool_source], dates=(start, end))
