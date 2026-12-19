"""Organic reporting using existing content and Facebook Page endpoints."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import plotly.graph_objects as go
import streamlit as st

from backend.metrics import previous_period
from backend.organic_scope import IMPRESSIONS, MEDIA, REACH, VIDEO, POLICY_VERSION
from frontend.organic_platform import CARD_SERIES, SESSIONS, cohort_metadata, platform_row

from frontend.client import APIError, call
from frontend.meta_daily_charts import COLORS
from frontend.organic_data import PLATFORMS, comparable, content_rows, days, lifetime_observations, metrics, publication_items, scoped_items
from frontend.views import table

RENDERER_VERSION = "organic-2026-12-15.1"


def measured_rows(items, details, start, end, errors, mode, commerce, sources, latest=False):
    """The same selection and observation feed the grid and its download."""
    from frontend.organic_conversions import attach
    rows = content_rows(items, details, start, end, errors, mode, sources=sources, latest=latest)
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for row in rows:
        attach(row, commerce, item=True)
        row["Export generated (UTC)"] = generated
        row["Publication filter"] = f"{start} to {end} (Toronto)"
    return rows


def ordered_rows(rows, metric=None):
    first = (["Item", metric, "Group median", "Next test"] if metric else
             ["Content", "Platform", MEDIA, "Combined views", "Views per day", "Combined Views per day", "Total engagements", "Engagement rate", "Age at observation (days)", IMPRESSIONS, "Visibility definition",
              "Unique media viewers", REACH, "Likes / Reactions", "Comments", "Shares", "Saves",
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
                                 hovertemplate=label + "<br>%{customdata}<br>%{y}<extra>%{fullData.name}</extra>"))
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=25, b=10), template="plotly_white",
                      hovermode="x unified", yaxis_title=label, legend=dict(orientation="h", y=-.25))
    fig.update_xaxes(type="date", range=[start, end + timedelta(days=1)])
    if "rate" in label:
        fig.update_yaxes(tickformat=".1%")
    return fig


def show(base, analysis=False, org_id=None, can_edit=False):
    if POLICY_VERSION != RENDERER_VERSION:
        st.error("Reporting modules have different versions. Restart the Streamlit app.")
        return
    from frontend.performance import enrich, review, cohort
    st.title("Content performance" if analysis else "Organic Marketing")
    if analysis:
        st.info("Only verified organic figures enter these comparisons. Website results use the selected dates.")
    platform = st.radio("Content platform" if analysis else "Organic platform", ["All Organic", *PLATFORMS],
                        format_func=lambda v: "All platforms" if analysis and v == "All Organic" else v,
                        horizontal=True, key=f"organic-platform:{base}")
    tools_key = f"organic-tools:{base}:{platform}"
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    end = today - timedelta(days=1)
    period = st.radio("Date range", ("7 days", "30 days", "90 days", "Custom"), index=1,
                      horizontal=True, key=f"organic-range:{base}")
    if period == "Custom":
        initial = st.session_state.pop("organic-window:" + base, (end - timedelta(days=29), end))
        dates = st.date_input("Start and end", initial, max_value=today,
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
    st.caption(f"{start} to {end} · Previous period {prior_start} to {prior_end}. Activity uses source reporting dates; publication counts use Toronto dates.")
    route = f"{base}/content"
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
                    if key in {"daily", "snapshots"}:
                        merged[key] = merged.get(key, []) + value
                    elif first == start and key != "tagged_landing":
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
    summary = st.container() if not analysis else None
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
    suffix = ("-latest" if latest else "-through-" + str(end)) if mode == "Lifetime Performance" else "-period"
    if not analysis:
        with summary:
            platforms = list(PLATFORMS) if platform == "All Organic" else [platform]
            platform_rows, platform_metrics = [], {}
            for name in platforms:
                subset = scoped_items(items, name)
                account_data = {}
                if name == "Instagram":
                    if (end-start).days < 30:
                        from frontend.instagram_report import account
                        try:
                            account_data = account(route, start, end, organic=True) or {}
                        except APIError as exc:
                            account_data = {"error": str(exc)}
                            st.warning(str(exc))
                    else:
                        account_data = {"error": "Select 30 days or fewer for account insights."}
                r, platform_metrics[name] = platform_row(name, subset, details, page, catalog["sources"],
                                                         start, end, commerce, errors, account_data)
                if name in ("Facebook", "Instagram") and mode == "Lifetime Performance":
                    cohort_items = publication_items(subset, start, end)
                    r.update(cohort_metadata(measured(cohort_items), end, latest))
                platform_rows.append(r)
            st.subheader("Organic Performance")
            st.caption("Page and account activity during the selected dates. Post coverage describes posts published in this window.")
            display_cards(platform_rows, platform_metrics, start, end, prior_start, prior_end)
            table(platform_rows, download_name=f"organic-platforms-strict-{platform}-{start}-{end}{suffix}.csv")
            st.caption("Facebook Page video plays count three seconds or nearly the whole video for shorter clips. "
                       "Instagram account totals require a separate organic segment. Post lifetime measurements appear below.")

    prefix = "content-review" if analysis else "organic-content"
    if analysis:
        goals = {"Awareness": (IMPRESSIONS if platform == "Shopify Blog" else MEDIA, "Test a stronger opening or cover"),
                 "Engagement": ("Total engagements per 1,000 views", "Test a question in the caption"),
                 "Traffic": ("Website sessions", "Test a clearer tagged link"),
                 "Sales": ("Purchases / sessions %", "Test the landing page offer")}
        goal = st.radio("Content goal", list(goals), horizontal=True)
        st.caption("Sharing and watch time are excluded because the imports lack an organic breakdown.")
        metric, test = goals[goal]
        peers = measured(content_items) if selected else rows
        if platform == "All Organic":
            st.caption("Each platform is ranked separately. Select Shopify Blog to compare search impressions.")
        ranked = [row for name in PLATFORMS for row in review(
            [enrich(r, end) for r in peers if r["Platform"] == name], metric, cohort, test)]
        rows = [r for r in ranked if selected is None or r["Content ID"] == selected]
        st.caption("Medians require three measured items of the same platform, format, basis and age in days (0–2, 3–6, 7–29, 30+). Suggestions are hypotheses. Compare similar video lengths.")
    if mode == "Lifetime Performance" and platform not in ("Shopify Blog", "Reddit"):
        st.caption(("Social metrics show the latest verified observation per measure, including later refreshes. " if latest else
                    f"Social metrics show the last verified observation per measure through {end} in Toronto. ") +
                   "Only verified organic figures are shown. Facebook views require a non-ad breakdown. "
                   "See Metric notes for excluded or missing figures.")
    elif platform not in ("Shopify Blog", "Reddit"):
        st.caption("Per-post social activity for these dates is unavailable. Choose Lifetime Performance to see observations.")
    st.caption("GA4 stages are independent totals from uniquely tagged sessions. Shopify confirms eligible orders by last visit. "
               "These stages do not identify one customer journey. Website results use each source’s time zone. GA4 purchases and Shopify orders "
               "use different attribution rules and may overlap. No matched tags means attribution could not be established.")
    if platform == "Instagram" and not rows:
        st.info("No original posts or Reels match these filters. Reposts are tracked separately.")
    if org_id and not analysis:
        st.button("Compare post and Reel performance", on_click=st.session_state.update,
                  args=({f"nav:{org_id}": "Reports & AI Insights", f"report:{org_id}": "Content performance"},))
    rows = ordered_rows(rows, metric if analysis else None)
    for r in rows:
        if publication == "All publication dates":
            r["Publication filter"] = publication
    table(rows, download_name=f"{prefix}-strict-{platform}-{selected or 'all'}-{mode.replace(' ', '-')}-{publication.replace(' ', '-')}-{start}-{end}{suffix}.csv")
    if not analysis:
        from frontend.enquiries import tools
        from frontend.boosts import show as show_boosts
        show_boosts(base, rows, start, end)
        tools(base, items, selected, platform, start, end, can_edit, commerce)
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
                table(measured([lookup[selected]]), download_name=f"instagram-detail-strict-{selected}-{mode}-{end}{suffix}.csv")
            else:
                (show_article if lookup[selected]["source"] == "shopify" else show_facebook)(lookup[selected], current)
    if platform == "Instagram" and not analysis:
        from frontend.instagram_report import register
        raw = st.session_state.get("reposts:" + route)
        if isinstance(raw, bytes):
            st.subheader("Reposts · manual evidence")
            st.caption("Repost counts have no verified organic breakdown. The register lists publications only.")
            table([{k: r[k] for k in ("Repost", "Date")} for r in register(raw, start, end)], download_name=f"reposts-{start}-{end}.csv")
    if values and not analysis:
        st.subheader("Performance Over Time")
        chart_metrics = [(k, v) for k, v in values.items() if any(v.get(d) is not None for d in days(prior_start, end))]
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
                  if chart_metrics else [], download_name=f"organic-daily-strict-{platform}-{selected or 'all'}-{start}-{end}.csv")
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
            show_content_marketing(base, PLATFORMS[tool_source], dates=(start, end), latest=latest)


def display_cards(rows, series, start, end, prior_start, prior_end):
    columns = st.columns(3)
    idx = 0
    for r in rows:
        name = r["Platform"]
        for field in ("Content published", VIDEO, MEDIA, IMPRESSIONS, REACH, "Organic account interactions",
                      "Organic article engaged sessions", "Google organic search clicks", SESSIONS,
                      "Verified organic enquiries", "Tagged sessions", "GA4 purchases", "Shopify orders"):
            value = r.get(field)
            if value is None:
                continue
            label = field if len(rows) == 1 else f"{name} · {field}"
            daily = series[name].get(CARD_SERIES.get(field), {})
            delta = comparable(daily, daily, start, end, prior_start, prior_end) if field == VIDEO else None
            note = (f"{name} · {field} · {start} to {end}. " +
                    (r["Metric notes"] + " " + r["Social coverage"] if field == VIDEO else
                     "Recorded using source reporting dates." if field != "Content published" else "Toronto publication dates."))
            columns[idx % 3].metric(label, f"{value:,.0f}", delta, help=note)
            idx += 1
