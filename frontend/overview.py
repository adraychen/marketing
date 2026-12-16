"""Business Overview. All drill-down and diagnostic fields stay off the summary."""
from datetime import datetime, timedelta
from html import escape
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from backend.metrics import previous_period
from backend.organic_scope import REPORT_ZONE
from frontend.client import APIError, call
from frontend.commerce import load_commerce, show_diagnostics
from frontend.marketing_overview import paid_sources
from frontend.meta_daily_charts import COLORS
from frontend.organic_data import days
from frontend.overview_data import (ORGANIC_COLUMNS, PAID_COLUMNS, change, count, money,
                                    organic_rows, paid_rows, spend_totals, store_summary, trend_series, window)
from frontend.views import table


def load(base, mode, start, end):
    params = {"start": str(start), "end": str(end)}
    data = load_commerce(base, start, end, overview=True)
    previous = load_commerce(base, *previous_period(start, end))
    ads, placements, meta = paid_sources(base, mode, start, end, overview=True)
    try:
        catalog = call(base + "/content")
    except APIError as exc:
        catalog = {"error": str(exc)}
    try:
        insights = call(base + "/content/organic-summary", params={**params, "overview": True})
    except APIError as exc:
        insights = {"error": str(exc)}
    return data, previous, ads, placements, meta, catalog, insights


def reporting_dates(base):
    end = datetime.now(REPORT_ZONE).date() - timedelta(days=1)
    title, controls = st.columns([1, 1])
    title.title("Overview")
    preset = controls.radio("Reporting period", ("7 days", "30 days", "90 days", "Custom"),
                            horizontal=True, index=1, key="overview-period:" + base, label_visibility="collapsed")
    if preset == "Custom":
        dates = controls.date_input("Reporting dates", (end - timedelta(days=29), end),
                                    max_value=end, key="overview-dates:" + base + ":False")
        if len(dates) != 2 or not 0 <= (dates[1] - dates[0]).days <= 365:
            st.info("Select a start and end date up to 366 days apart.")
            return None
        start, end = dates
    else:
        start = end - timedelta(days=int(preset.split()[0]) - 1)
    title.markdown(f"**{start:%b %d, %Y} – {end:%b %d, %Y}**  ·  America/Toronto")
    return start, end


def navigate(base, target, start, end):
    org = base.rsplit("/", 1)[-1]
    if target == "Connections & Sync":
        st.session_state[f"connections:{org}"] = True
        return
    st.session_state[f"nav:{org}"] = target
    if target == "Paid Advertising":
        st.session_state[f"paid:{org}"] = "All Paid"
        st.session_state["paid-window:" + base] = (start, end)
    else:
        st.session_state[f"organic-platform:{base}"] = "All Organic"
        st.session_state[f"organic-range:{base}"] = "Custom"
        st.session_state["organic-window:" + base] = (start, end)


def compact_table(columns, rows):
    if not rows:
        st.caption("No connected sources for this period.")
        return
    head = "".join(f"<th scope='col'>{escape(k)}</th>" for k in columns)
    body = []
    for row in rows:
        cells = "".join(f'<td data-field="{escape(k)}">{escape(str(row[k]))}</td>' for k in columns)
        body.append(f"<tr>{cells}</tr>")
    st.html(f'<div class="ov-table"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def cards(now, before, data, previous, spend, ad_status):
    entries = [
        ("Store sales", money(now["sales"]), "sales",
         "All eligible Shopify orders, including unattributed orders. Current shop totals include taxes, shipping, discounts and refund adjustments."),
        ("Store orders", count(now["orders"]), "orders",
         "Paid and partially refunded orders by Shopify creation date. Excludes test, canceled and fully refunded orders."),
        ("Advertising spend", money(spend), None,
         "Actual reported spend by currency. Paid boosts are already included in Meta delivery. Budgets are excluded."),
        ("Website sessions", count(now["sessions"]), "sessions",
         "All GA4 sessions on the store, counted once using the site-wide session report. Import rows are not visits.")]
    with st.container(key="ov-cards"):
        for col, (label, value, field, help_text) in zip(st.columns(4), entries):
            delta = change(now, before, data, previous, field) if field else None
            if delta:
                help_text += " Change from the preceding equal-length period. A zero baseline has no percentage change."
            col.metric(label, value, delta, border=True, help=help_text,
                       delta_color="off" if delta == "Prior period 0" else "normal")
    notes = []
    if now["last"]:
        notes.append(f"Last eligible order on {now['last']:%B %d, %Y}, outside these dates.")
    if ad_status == "partial":
        notes.append("Spend covers reported sources only.")
    if notes:
        st.caption(" ".join(notes))


@st.fragment
def trend(start, end, data, ads, now, spend):
    with st.container(border=True, key="ov-trend"):
        left, right = st.columns([1, 1.1])
        left.markdown("#### Daily trend")
        metric = right.radio("Daily metric", ["Website sessions", "Store sales", "Advertising spend"],
                             horizontal=True, label_visibility="collapsed")
        series = trend_series(metric, start, end, data, ads, now, spend)
        if len(series) > 1:
            unit = st.selectbox("Currency", sorted(series))
        else:
            unit = next(iter(series), "")
        traces = series.get(unit, {}) if metric == "Advertising spend" else {metric: series.get(unit, [])}
        if not any(v is not None for values in traces.values() for v in values):
            if metric == "Store sales" and now["orders"] == 0:
                st.caption("No eligible orders during these dates. No daily sales to plot.")
            else:
                st.caption("Daily measurements are unavailable for this selection. See the period totals above.")
            return
        fmt = ",.0f" if unit == "sessions" else ",.2f"
        fig = go.Figure()
        for index, (name, values) in enumerate(traces.items()):
            fig.add_scatter(x=days(start, end), y=values, name=name, connectgaps=False,
                            mode="lines+markers", line=dict(width=2.4, color=COLORS[index % len(COLORS)]),
                            marker=dict(size=5), fill="tozeroy" if len(traces) == 1 and None not in values else None,
                            fillcolor="rgba(0,127,120,.08)",
                            hovertemplate=name + "  %{y:" + fmt + "} " + unit + "<extra></extra>")
        fig.update_layout(height=232 if len(traces) > 1 else 202, template="plotly_white",
                          margin=dict(t=8, b=8, l=8, r=8), legend=dict(orientation="h", y=-.2),
                          showlegend=len(traces) > 1, hovermode="x unified", paper_bgcolor="rgba(0,0,0,0)")
        fig.update_xaxes(type="date", tickformat="%b %d", nticks=7, showgrid=False)
        fig.update_yaxes(title_text="Sessions" if unit == "sessions" else unit,
                         rangemode="tozero", nticks=5, gridcolor="#E8EEF1")
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "scrollZoom": False})
        note = f"{metric} · {start:%b %d, %Y} – {end:%b %d, %Y} · {unit}"
        if any(None in v for v in traces.values()):
            note += " · Gaps mark days without sufficient data."
        st.caption(note)


def attention(now, ad_status, organic_status, gaps, untracked, data):
    result = []
    for source, status, impact in (("Shopify", now["shop"], "Orders and revenue may be incomplete."),
                                   ("GA4", now["ga"], "The session total may be incomplete.")):
        if status != "current":
            result.append((f"Check {source} coverage", impact, "Connections & Sync"))
    if ad_status != "current":
        result.append(("Review spend coverage", "Some ad costs may be missing.", "Paid Advertising"))
    if not window(data, "ga4_channels") and now["ga"] == "current":
        result.append(("Check GA4 channel imports", "Sessions cannot be reliably attributed.", "Connections & Sync"))
    if untracked:
        result.append(("Register missing post links", "Some " + " and ".join(untracked) +
                       " posts have no tracking link, so visits and orders cannot be tied to them.", "Organic Marketing"))
    if gaps:
        result.append(("Check " + " and ".join(gaps) + " insights",
                       "Some posts lack verified organic measurements. Their performance remains unknown.", "Organic Marketing"))
    elif organic_status == "unavailable":
        result.append(("Check the content import", "Publication counts are unavailable.", "Connections & Sync"))
    return result[:3]


def show(base, mode):
    st.html(Path(__file__).with_name("overview.css"))
    dates = reporting_dates(base)
    if not dates:
        return
    start, end = dates
    with st.spinner("Loading store and marketing results…"):
        data, previous, ads, placements, meta, catalog, insights = load(base, mode, start, end)
    now = store_summary(data, start, end)
    before = store_summary(previous, *previous_period(start, end))
    spend, ad_status = spend_totals(ads)
    paid = paid_rows(ads, placements, meta, data)
    organic, org_status, enquiries, gaps, untracked = organic_rows(catalog, insights, data, start, end)
    # Ad delivery can be complete while attribution is missing. Only the
    # delivery status controls the spend card's coverage note.
    ads_summary = ad_status
    if ad_status == "current" and (any(r["Status"] != "Tracked" and r["Platform"] != "Other Meta placements"
                                      for r in paid) or not window(data, "ga4_channels")):
        ads_summary = "partial"
    statuses = [("Shopify", now["shop"]), ("GA4", now["ga"]), ("Ads", ads_summary), ("Organic", org_status)]
    st.html('<div class="ov-status">' + "".join(
        f'<span class="{state}"><b>{name}</b> {state}</span>' for name, state in statuses) + '</div>')
    cards(now, before, data, previous, spend, ad_status)
    trend(start, end, data, ads, now, spend)
    zones = {r.get("Platform") or {"shopify_orders": "Shopify"}.get(r.get("source"), "GA4"): r["timezone"]
             for r in [*data.get("coverage", []), *ads] if r.get("timezone") and r["timezone"] != REPORT_ZONE.key}
    if zones:
        st.caption("Reporting days use " + " and ".join(f"{zone} for {name}" for name, zone in zones.items()) + ".")
    for title, action, target, columns, rows in (
            ("Paid marketing", "View Paid Ads", "Paid Advertising", PAID_COLUMNS, paid),
            ("Organic marketing", "View Organic Marketing", "Organic Marketing", ORGANIC_COLUMNS, organic)):
        with st.container(key="ov-" + columns[0].lower()):
            left, right = st.columns([2, 1])
            left.subheader(title)
            right.button(action, on_click=navigate, args=(base, target, start, end), width="stretch")
            compact_table(columns, rows)
            if title == "Paid marketing":
                st.caption("GA4 tracks visits. Shopify credits orders only when the last recorded visit has verified tags. Unspecified Meta traffic has no verified placement.")
            else:
                st.caption("Published counts new content. Tracked sessions and orders can come from older posts or articles. Only verified organic tags qualify.")
                if enquiries:
                    st.write("Confirmed organic enquiries · " + " · ".join(enquiries))
    needs = attention(now, ad_status, org_status, gaps, untracked, data)
    st.subheader("Needs attention")
    if not needs:
        st.caption("No priority issues identified for this period.")
    for i, (title, why, target) in enumerate(needs):
        left, right = st.columns([3, 1])
        left.markdown(f"**{title}**  \n{why}")
        right.button("Open " + target, key=f"ov-check-{i}", on_click=navigate, args=(base, target, start, end))
    show_diagnostics(data)
    with st.expander("Advertising and organic source details", expanded=False):
        st.caption("Spend uses account delivery once. Placements break down Meta delivery. Tracked sessions require compatible session and manual campaign evidence. Shopify uses the eligible order’s last recorded visit.")
        table([{k: v for k, v in r.items() if k != "daily"} for r in ads])
        table(catalog.get("sources", []))
        table(insights.get("social", []))
        table(insights.get("rows", []))
        for source in (catalog, insights):
            if source.get("error"):
                st.warning(source["error"])
