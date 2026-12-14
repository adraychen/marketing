"""Organic reporting using existing content and Facebook Page endpoints."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import plotly.graph_objects as go
import streamlit as st

from backend.metrics import previous_period
from frontend.client import APIError, call
from frontend.meta_daily_charts import COLORS
from frontend.organic_data import PLATFORMS, comparable, content_rows, days, engagement_rate, lifetime_observations, metrics, publication_items, published, scoped_items, total
from frontend.views import table


def measured_rows(items, details, start, end, errors, mode, commerce, sources, latest=False):
    """The same selection and observation feed the grid and its download."""
    from frontend.organic_conversions import attach
    rows = content_rows(items, details, start, end, errors, mode, sources=sources, latest=latest)
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for row in rows:
        attach(row, commerce, item=True)
        row["Export generated (UTC)"] = generated
    return rows


def ordered_rows(rows, metric=None):
    first = (["Item", metric, "Group median", "Next test"] if metric else
             ["Content", "Platform", "Views / Impressions", "Visibility definition", "Organic views",
              "Unique media viewers", "Reach", "Likes / Reactions", "Comments", "Shares", "Saves",
              "Post clicks", "Link clicks", "Website sessions", "GA4 purchases", "Shopify orders", "Shopify revenue"])
    first += ["Content type", "Publication date (UTC)", "Data status", "Observed at (UTC)", "Metric notes"]
    return [{**{k: r.get(k) for k in first}, **r} for r in rows]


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


def show(base, analysis=False, org_id=None):
    from frontend.performance import enrich, review, cohort
    st.title("Content performance" if analysis else "Organic Marketing")
    if analysis:
        st.info("Facebook totals may include paid delivery. Instagram media views are organic. Website results use the selected dates.")
    platform = st.radio("Content platform" if analysis else "Organic platform", ["All Organic", *PLATFORMS],
                        format_func=lambda v: "All platforms" if analysis and v == "All Organic" else v,
                        horizontal=True, key=f"organic-platform:{base}")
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
    from frontend.organic_conversions import attach, links
    catalog = call(route)
    commerce = {}
    if platform != "Reddit":
        try:
            commerce = call(base + "/commerce", params={"start": str(start), "end": str(end)})
        except APIError as exc:
            commerce = {"error": True}
            st.warning(f"Website conversion report unavailable. {exc}")
    items = scoped_items(catalog["items"], platform)
    details, errors = {}, {}
    page = {"page": [], "availability": [], "manual": [], "pages": []}
    # Separate requests keep each period within the existing API's 366-day limit.
    with st.spinner("Loading organic performance…"):
        for item in items:
            merged = {}
            for first, last in ((prior_start, prior_end), (start, end)):
                try:
                    response = call(f"{route}/items/{item['id']}", params={"start": str(first), "end": str(last)})
                except APIError as exc:
                    if first == start:
                        errors[item["id"]] = str(exc)
                    else:
                        errors[f"Comparison for {item['title']}"] = str(exc)
                    continue
                for key, value in response.items():
                    if key in {"daily", "tagged_landing", "snapshots"}:
                        merged[key] = merged.get(key, []) + value
                    elif first == start:
                        merged[key] = value
            if item["id"] not in errors:
                details[item["id"]] = merged
        if platform in ("All Organic", "Facebook"):
            try:
                for first, last in ((prior_start, prior_end), (start, end)):
                    response = call(f"{route}/facebook-analytics", params={"start": str(first), "end": str(last)})
                    page["page"].extend(response["page"])
                    page["availability"] = response["availability"]
            except APIError as exc:
                errors["Facebook Page"] = str(exc)
    if not analysis:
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
            if name == "Instagram" and (end-start).days < 30:
                from frontend.instagram_report import account
                try:
                    organic = account(route, start, end, organic=True) or {}
                except APIError as exc:
                    organic = {}
                    row["Data status"] = "Authentication failed" if "Authentication failed" in str(exc) else "Insights unavailable"
                    st.warning(str(exc))
                    if not subset:
                        row["Content published"] = None
                row.update({"Views / Impressions": organic.get("Views"), "Reach": organic.get("Accounts reached"),
                            "Engagements": organic.get("Interactions"),
                            "Engagement definition": "Account organic interactions" if organic.get("Interactions") is not None else "No separate account organic interactions",
                            "Visibility definition": "Account organic views" if organic.get("Views") is not None else "No separate account organic views"})
                if any(v is not None for v in organic.values()):
                    row["Data status"] = "Partial"
            attach(row, commerce)
            platform_rows.append(row)
        # Never combine different visibility definitions or overlapping attribution scopes.
        columns = st.columns(3)
        for index, (label, field) in enumerate((("Content Published", "Content published"), ("Views / Impressions", "Views / Impressions"),
                                               ("Engagements", "Engagements"), ("Link Clicks", "Link clicks"),
                                               ("Website Sessions", "Website sessions"), ("GA4 purchases", "Conversions"))):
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
                if (len(scoped_items(items, name)) == 1 or metric.startswith("Facebook organic")) and not (field in ("Website sessions", "Conversions") and platform_rows[platforms.index(name)].get("Tagged sessions") is not None):
                    delta = comparable(series, series, start, end, prior_start, prior_end)
            if not reported:
                continue
            columns[index % 3].metric(label, f"{number:,.0f}" if number is not None else "—", delta,
                                      help=f"Reported scope: {scope}. See platform rows for metric definitions. Incompatible totals are not combined.")
        st.caption("GA4 counts purchases from tagged sessions. Shopify credits eligible orders to the last tagged visit. These can describe the same purchase. A blank means there is no verified figure.")
        platform_rows = [{**{k: r.get(k) for k in ("Platform", "Content published", "GA4 purchases", "Shopify orders", "Shopify revenue", "GA4 attribution", "Shopify attribution")}, **r} for r in platform_rows]
        table(platform_rows, download_name=f"organic-platforms-{platform}-{start}-{end}.csv")
        st.caption("Facebook shows organic Page video views of at least 3 seconds. Instagram account metrics "
                   "require a separate organic figure and up to 30 days. See individual posts below for lifetime figures.")
    st.subheader("Content by publication date")
    publication = st.radio("Content publication", ("Published during selected dates", "All publication dates"),
                           index=0, horizontal=True, key=f"organic-publication:{base}")
    content_items = publication_items(items, start, end, publication == "Published during selected dates")
    lookup = {i["id"]: i for i in content_items}
    selection_key = f"organic-content:{base}:{platform}"
    if st.session_state.get(selection_key) is not None and st.session_state.get(selection_key) not in lookup:
        st.session_state[selection_key] = None
    selected = st.selectbox("Published content" if analysis else "Organic content", [None, *lookup], key=f"organic-content:{base}:{platform}",
                            format_func=lambda key: "All content" if key is None else f"{lookup[key]['title']} · {key}")
    selected_items = scoped_items(content_items, platform, selected)
    values = metrics(selected_items, details, page if selected is None and platform in ("All Organic", "Facebook") else None)
    values = {k: v for k, v in values.items() if "all traffic" not in k and "all article" not in k and "Page-wide" not in k}
    mode = st.radio("Content performance basis", ("Lifetime Performance", "Selected Period Performance"),
                    index=0, horizontal=True, key=f"organic-basis:{base}")
    latest = False
    if mode == "Lifetime Performance" and platform not in ("Shopify Blog", "Reddit"):
        cutoff = st.radio("Lifetime observation", ("Through selected end date", "Latest available"),
                          horizontal=True, key=f"organic-cutoff:{base}",
                          help="Use the last observation through the end date to reproduce a historical report. "
                               "Latest available can include later activity and corrections.")
        latest = cutoff == "Latest available"

    def measured(subset):
        return measured_rows(subset, details, start, end, errors, mode, commerce, catalog["sources"], latest)

    rows = measured(selected_items)
    prefix = "content-review" if analysis else "organic-content"
    if analysis:
        goals = {"Awareness": ("Views / Impressions", "Test a stronger opening or cover"),
                 "Engagement": ("Total engagements per 1,000 views", "Test a question in the caption"),
                 "Sharing": ("Shares per 1,000 views", "Test a useful product comparison"),
                 "Retention": ("Reel average watch time (seconds)", "Show the product earlier"),
                 "Traffic": ("Website sessions", "Test a clearer tagged link"),
                 "Sales": ("Purchases / sessions %", "Test the landing page offer")}
        goal = st.radio("Content goal", list(goals), horizontal=True)
        metric, test = goals[goal]
        peers = measured(content_items) if selected else rows
        ranked = review([enrich(r, end) for r in peers], metric, cohort, test)
        rows = [r for r in ranked if selected is None or r["Content ID"] == selected]
        st.caption("Medians require three measured items of the same platform, format, basis and age in days (0–2, 3–6, 7–29, 30+). Suggestions are hypotheses. Compare similar video lengths.")
    if mode == "Lifetime Performance" and platform not in ("Shopify Blog", "Reddit"):
        st.caption(("Social metrics show the latest observation per post, including later refreshes. " if latest else
                    f"Social metrics show the last observation per post through {end}. ") +
                   "Facebook views and interactions may include paid delivery. Organic views are a subset. "
                   "Instagram media views are organic. See Metric notes for missing figures.")
    elif platform not in ("Shopify Blog", "Reddit"):
        st.caption("Per-post social activity for these dates is unavailable. Choose Lifetime Performance to see observations.")
    st.caption("Website results use the selected dates in each source’s time zone. GA4 purchases and Shopify orders "
               "use different attribution rules and may overlap. No matched tags means attribution could not be established.")
    if platform == "Instagram" and not rows:
        st.info("No original posts or Reels match these filters. Reposts are tracked separately.")
    if org_id and not analysis:
        st.button("Compare post and Reel performance", on_click=st.session_state.update,
                  args=({f"nav:{org_id}": "Reports & AI Insights", f"report:{org_id}": "Content performance"},))
    rows = ordered_rows(rows, metric if analysis else None)
    suffix = "-latest" if latest else ""
    table(rows, download_name=f"{prefix}-{platform}-{selected or 'all'}-{mode.replace(' ', '-')}-{publication.replace(' ', '-')}-{start}-{end}{suffix}.csv")
    if rows and not analysis and platform != "Reddit":
        with st.expander("Create tracking links for these items"):
            st.caption("Use each link only for its named item. Choose a product or collection page, then copy the URL to the post or a dedicated profile link. Existing UTM tags are replaced. These links track future clicks.")
            destination = st.text_input("Store destination", "https://okoostore.com/", key=f"store-link:{base}")
            if isinstance(destination, str) and destination:
                try:
                    table(links(rows, destination), download_name=f"tracking-links-{platform}-{start}-{end}.csv")
                except ValueError as exc:
                    st.warning(str(exc))
    if analysis and selected is not None and selected in details and not st.session_state.get(tools_key, False):
        from frontend.content_marketing import external_link, show_article, show_facebook
        external_link(lookup[selected].get("url"), "Open published content")
        with st.expander("Content details and lifetime observations"):
            data = details[selected]
            current = {**data, "daily": [r for r in data.get("daily", []) if str(start) <= str(r["day"]) <= str(end)],
                       "snapshots": [r for r in data.get("snapshots", []) if str(start) <= str(r["observed_day"]) <= str(end)]}
            if mode == "Lifetime Performance" and lookup[selected]["source"] == "facebook":
                current["snapshots"] = lifetime_observations(data, end, latest)
                current["lifetime_as_of"] = rows[0].get("Observed at (UTC)") if rows else None
            if lookup[selected]["source"] == "instagram":
                table(measured([lookup[selected]]), download_name=f"instagram-detail-{selected}-{mode}-{end}{suffix}.csv")
                observed = max(lifetime_observations(data, end, latest), key=lambda r: str(r["observed_at"]), default={})
                table([{"Metric": k, "Availability": v} for k, v in observed.get("metrics", {}).get("availability", {}).items()],
                      download_name=f"instagram-availability-{selected}-{end}.csv")
            else:
                (show_article if lookup[selected]["source"] == "shopify" else show_facebook)(lookup[selected], current)
    if platform == "Instagram" and not analysis:
        from frontend.instagram_report import register
        raw = st.session_state.get("reposts:" + route)
        if isinstance(raw, bytes):
            st.subheader("Reposts · manual evidence")
            table(register(raw, start, end), download_name=f"reposts-{start}-{end}.csv")
    if values and not analysis:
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
        st.caption("Previous period is aligned by day; hover shows its original date.")
        with st.expander("Download daily activity"):
            table([{"Date": day, "Period": "Selected" if str(start) <= day <= str(end) else "Previous",
                    **{label: series.get(day) for label, series in chart_metrics}} for day in days(prior_start, end)]
                  if chart_metrics else [], download_name=f"organic-daily-{platform}-{selected or 'all'}-{start}-{end}.csv")
    with st.expander("Source status and measurement availability"):
        relevant_sources = {"ga4_channels", "shopify_orders"} if platform != "Reddit" else set()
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
    if not analysis and platform in ("All Organic", "Facebook", "Shopify Blog"):
        if st.checkbox("Open existing content tools", key=tools_key):
            from frontend.content_marketing import show_content_marketing
            tool_source = platform
            if platform == "All Organic":
                tool_source = st.radio("Content tools platform", ["Facebook", "Shopify Blog"], horizontal=True)
            show_content_marketing(base, PLATFORMS[tool_source], dates=(start, end))
