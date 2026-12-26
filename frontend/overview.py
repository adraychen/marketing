"""Business Overview. All drill-down and diagnostic fields stay off the summary."""
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from backend.organic_scope import REPORT_ZONE
from frontend.client import APIError, call
from frontend.overview_data import (KPI, ORGANIC_COLUMNS, PAID_COLUMNS, SYNC_COLUMNS, card_value,
                                    organic_details, organic_rows, paid_rows, sync_rows, visits_csv)

PERIODS = ("Last 7 days", "Last 30 days", "Last 90 days", "Lifetime", "Custom date range")
COLORS = {"Total": "#17283b", "Google Ads": "#5367c8", "Meta Ads": "#007f78",
          "Reddit Ads": "#c07827", "ChatGPT Ads": "#aa4b7b"}


def reporting_dates(base):
    end = datetime.now(REPORT_ZONE).date() - timedelta(days=1)
    title, controls = st.columns([1, 2.5], vertical_alignment="center")
    title.title("Overview")
    preset = controls.radio("Reporting period", PERIODS, horizontal=True, index=1,
                            key="overview-period:" + base, label_visibility="collapsed")
    if preset == "Custom date range":
        dates = controls.date_input("Reporting dates", (end - timedelta(days=29), end),
                                    min_value=date(1900, 1, 1), max_value=end, key="ov-dates:" + base)
        if len(dates) != 2 or dates[0] > dates[1]:
            st.info("Select a start and end date.")
            return None
        return dates
    start = None if preset == "Lifetime" else end - timedelta(days=int(preset.split()[1]) - 1)
    return start, end


def navigate(base, target, start, end):
    org = base.rsplit("/", 1)[-1]
    if target == "Connections & Sync":
        st.session_state[f"connections:{org}"] = True
        return
    st.session_state[f"nav:{org}"] = target
    # Detail endpoints retain their existing 366-day maximum.
    start = max(start, end - timedelta(days=365))
    if target == "Paid Advertising":
        st.session_state[f"paid:{org}"] = "All Paid"
        st.session_state["paid-window:" + base] = (start, end)
    else:
        st.session_state[f"organic-platform:{base}"] = "All Organic"
        st.session_state[f"organic-range:{base}"] = "Custom"
        st.session_state["organic-window:" + base] = (start, end)


def compact_table(columns, rows, costs=None):
    if not rows:
        st.caption("No connected sources for this period.")
        return
    head = "".join(f"<th scope='col'>{escape(k)}</th>" for k in columns)
    body = []
    for index, row in enumerate(rows):
        cells = []
        for k in columns:
            title = ""
            if k == "Spend (CAD)" and costs and costs[index]["spend"] is not None:
                amount = costs[index]["spend"]
                title = f' title="CAD {amount:,.6f}"'
            cells.append(f'<td data-field="{escape(k)}"{title}>{escape(str(row[k]))}</td>')
        body.append(f"<tr>{''.join(cells)}</tr>")
    kind = "status" if columns == SYNC_COLUMNS else "paid" if columns == PAID_COLUMNS else "organic" if columns == ORGANIC_COLUMNS else "sales"
    st.html(f'<div class="ov-table ov-{kind}"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def sales_channels(report):
    st.subheader("Sales by Marketing Channel")
    data, values = report["attribution"], report["values"]
    columns = ("Marketing channel", "Traffic type", "Store orders", f"Store sales ({report['currency'] or 'CAD'})")
    if values["orders"] is None:
        st.caption("Order data unavailable for this selection. Attribution coverage N/A.")
        return
    coverage = f"{data['coverage']:.1%}" if data["coverage"] is not None else "N/A"
    st.caption(f"Attribution coverage {coverage} · {data['identified']} of {int(values['orders'])} orders with an identified source")
    rows = [*data["rows"], dict(channel="Total", traffic="", orders=values["orders"], sales=values["sales"])]
    compact_table(columns, [dict(zip(columns, (r["channel"], r["traffic"], f"{r['orders']:,.0f}",
                                               f"{r['sales']:,.2f}" if r["sales"] is not None else "N/A")))
                            for r in rows])
    st.caption("Shopify last non-direct click, with last-visit evidence when unavailable. "
               "Each eligible order counts once. Ad platform conversions are reported separately.")


def cards(report):
    with st.container(key="ov-cards"):
        for col, (field, (label, help_text)) in zip(st.columns(6, gap="small"), KPI.items()):
            before = report["prior"].get(field)
            delta = None
            if before:
                delta = f"{(report['values'][field] - before) / before:+.1%}"
                help_text += " Change from the preceding equal-length period."
            col.metric(label, card_value(report, field), delta, border=True, help=help_text)
    notes = []
    if report["last"]:
        notes.append(f"Last eligible order on {date.fromisoformat(report['last']):%b %d, %Y}.")
    for row in report["statuses"]:
        if row["label"].endswith(" Organic") or row["state"] == "Current and complete":
            continue
        if row["label"] == "Shopify human sessions":
            notes.append("Website Visits · " + row["note"])
        elif row["label"] == "Shopify":
            notes.append("Orders and sales · " + row["state"].lower() + ".")
        elif row["label"].endswith(" Ads"):
            notes.append(row["label"] + " · " + row["state"].lower() + ".")
    if report["values"]["orders"] and report["values"]["blended"] is None:
        notes.append("Cost per order needs full order and spend coverage.")
    if notes:
        st.caption("  ".join(notes))


def figure(report, field):
    metric = KPI[field][0]
    unit = {"sales": report["currency"], "orders": "Orders", "visits": "Sessions", "spend": "CAD"}[field]
    traces = report["daily"][field] if field == "spend" else {metric: report["daily"][field]}
    fmt = ",.2f" if field in ("sales", "spend") else ",.0f"
    fig = go.Figure()
    for name, values in traces.items():
        if not any(v is not None for v in values):
            continue
        fig.add_scatter(x=report["days"], y=values, name=name, connectgaps=False, mode="lines+markers",
                        line=dict(width=2.6 if name == "Total" else 2, color=COLORS.get(name, "#007f78")),
                        marker=dict(size=5), fill="tozeroy" if len(traces) == 1 and None not in values else None,
                        fillcolor="rgba(0,127,120,.08)",
                        hovertemplate="%{x|%b %d, %Y} · " + name + "  %{y:" + fmt + "} " + str(unit) + "<extra></extra>")
    fig.update_layout(height=242, template="plotly_white", margin=dict(t=6, b=6, l=6, r=6),
                      legend=dict(orientation="h", y=-.22), showlegend=True, hovermode="x unified",
                      paper_bgcolor="rgba(0,0,0,0)")
    fig.update_xaxes(type="date", tickformat="%b %d" if len(report["days"]) < 365 else "%b %Y",
                     range=[report["start"], report["end"]] if len(report["days"]) > 1 else None,
                     nticks=7, showgrid=False)
    fig.update_yaxes(title_text=unit, rangemode="tozero", nticks=5, gridcolor="#E8EEF1",
                     tickformat=",.2f" if field in ("sales", "spend") else ",d",
                     dtick=1 if field == "orders" and max((v or 0 for v in traces[metric]), default=0) < 5 else None)
    return fig


@st.fragment
def trend(report):
    with st.container(border=True, key="ov-trend"):
        left, right = st.columns([1, 2.5])
        left.markdown("#### Daily performance")
        choices = {KPI[k][0]: k for k in ("visits", "sales", "orders", "spend")}
        metric = right.radio("Daily metric", list(choices), horizontal=True, label_visibility="collapsed")
        field = choices[metric]
        fig = figure(report, field)
        if not fig.data:
            st.caption("No daily measurements for these dates.")
            return
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "scrollZoom": False})
        if field == "spend":
            st.caption("Total sums reported delivery by day. Gaps mean no observation. Reddit reports in UTC.")
        elif any(v is None for v in report["daily"][field]):
            st.caption("Gaps mark dates without measurements. Totals include reported dates only.")


def show(base, mode):
    st.html(Path(__file__).with_name("overview.css"))
    dates = reporting_dates(base)
    if not dates:
        return
    start, end = dates
    from frontend.meta_account_filter import choose
    params = {"end": str(end), "account_id": choose(base, mode)}
    if params["account_id"]:
        st.caption("The account filter applies to Meta spend and delivery. Store sales and channel attribution cover the entire store.")
    if start:
        params["start"] = str(start)
    try:
        with st.spinner("Loading stored results…"):
            report = call(base + "/overview", params=params, timeout=45)
    except APIError as exc:
        st.error(str(exc))
        return
    start, end = date.fromisoformat(report["start"]), date.fromisoformat(report["end"])
    st.markdown(f"**{start:%b %d, %Y} – {end:%b %d, %Y}**  ·  America/Toronto")
    if report.get("visits_source") != "shopify_human_sessions":
        st.warning("Overview is updating. Refresh after the reporting service restarts.")
        return
    cards(report)
    trend(report)
    st.download_button("Download Website Visits CSV", visits_csv(report),
                       f"website-visits-{start}-{end}.csv", "text/csv", key="overview-visits-export",
                       on_click="ignore")
    if "attribution" in report:
        sales_channels(report)
    if (end - start).days > 365:
        st.caption("Overview includes the full selection. Detail pages open the last 366 days.")
    for title, action, target, columns, rows in (
            ("Paid advertising", "View Paid Ads", "Paid Advertising", PAID_COLUMNS, paid_rows),
            ("Organic content", "View Organic Marketing", "Organic Marketing", ORGANIC_COLUMNS, organic_rows)):
        left, right = st.columns([3, 1], vertical_alignment="center")
        left.subheader(title)
        right.button(action, on_click=navigate, args=(base, target, start, end), width="stretch")
        compact_table(columns, list(rows(report)), report["paid"] if columns == PAID_COLUMNS else None)
        if columns == PAID_COLUMNS:
            if any(r["label"].endswith(" Ads") and r["state"] != "Current and complete" for r in report["statuses"]):
                st.caption("Spend includes available CAD delivery only. Check source coverage below.")
            st.caption("Meta includes boosts once. Meta conversions are website purchases. Partial counts include reported purchases only. Totals use unrounded costs. Conversions use each platform’s attribution and may overlap. N/A means unavailable or inapplicable.")
        else:
            for row in report["organic"]:
                if row.get("posts") and "coverage" in row:
                    st.caption(organic_details(row))
            st.caption("Posts published in range · Latest reported lifetime values through the end date. "
                       "Combined includes any paid delivery. View splits overlap the total. "
                       "Reach is never summed across posts. N/A means unavailable or inapplicable.")
            st.caption("Engagement uses interactions ÷ views from matched observations only. "
                       "GA4 visits use tagged sessions in range, including older posts.")
    with st.expander("Data Synchronization Status", expanded=False):
        compact_table(SYNC_COLUMNS, list(sync_rows(report)))
        st.caption("History spans stored observations and import windows. Gaps may exist. Social history uses publication dates. Sync times use Toronto time.")
        st.button("Connections & Sync", on_click=navigate, args=(base, "Connections & Sync", start, end))
