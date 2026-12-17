"""Shared Streamlit surface for Meta, Facebook and Instagram paid delivery."""
import csv
from datetime import date, datetime, timedelta
from io import StringIO
import json
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend.meta_analysis import OBJECTIVES
from backend.meta_performance import LEVELS, TYPES
from frontend.client import APIError, call

PERIODS = ("Last 7 days", "Last 30 days", "Last 90 days", "Lifetime", "Custom date range")
LABELS = {
    "spend":"Spend", "impressions":"Impressions", "inline_link_clicks":"Link clicks", "link_cpc":"Cost per link click",
    "website_purchases":"Meta purchases", "website_purchase_value":"Meta purchase value", "meta_cpa":"Meta CPA",
    "meta_roas":"Meta ROAS", "orders":"Shopify orders", "sales":"Shopify sales", "shop_cpa":"Shopify CPA",
    "shop_roas":"Shopify ROAS", "cpm":"CPM", "reach":"Reach", "frequency":"Frequency", "clicks":"All clicks",
    "ctr":"All-click CTR", "link_ctr":"Link CTR", "cpc":"Cost per all click", "landing":"Landing page views",
    "visits":"GA4 visits", "reactions":"Reactions", "comments":"Comments", "shares":"Shares", "saves":"Saves",
    "engagement":"Post engagement", "profile":"Profile visits", "engagement_rate":"Engagement rate",
    "cpe":"Cost per engagement", "leads":"Leads", "cpl":"Cost per lead", "new_customers":"New customers",
    "newsletter":"Newsletter sign-ups", "registrations":"Registrations", "carts":"Website adds to cart",
    "checkouts":"Website checkouts started", "product_views":"Website content views",
    "video":"Video views", "gross_margin":"Estimated margin before ad costs",
}
UNITS = {"ctr","link_ctr","engagement_rate"}
MONEY = {"spend","cpm","cpc","link_cpc","website_purchase_value","meta_cpa","sales","shop_cpa","cpe","cpl","gross_margin"}
COLORS = {"facebook":"#2563bb","instagram":"#ac4587","audience_network":"#d08629","threads":"#7455ac",
          "whatsapp":"#0e926f","unknown":"#778b9b","messenger":"#2193b0","total":"#17283b"}
NA = "N/A"


def fmt(k, v):
    if v is None:
        return NA
    if k in UNITS:
        return f"{v:.2%}"
    if k in MONEY:
        return f"${v:,.2f}"
    if k.endswith("roas"):
        return f"{v:.2f}×"
    return f"{v:,.2f}" if k == "frequency" else f"{v:,.0f}"


def shown(sample, key):
    v = sample["values"][key]
    return fmt(key, v) + (" *" if v is not None and key in sample["partial"] else "")


def coverage(sample):
    return ("Partial dates" if not sample["complete"] else "Full dates") + f" · {sample['rows']} rows"


def safe(value):
    if value is None or value == "":
        return NA
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export_csv(report, level):
    result = StringIO(newline="")
    writer = None
    for r in report["levels"][level] + report["levels"]["Total"]:
        scope = report["scope"]
        row = {**scope, "level":level, "item":r["label"], "platform":r["id"] if level=="Platforms" and r["id"]!="Total" else scope["platform"],
               "attribution":"Meta website pixel / Shopify last non-direct click with last visit fallback / GA4 paid sessions",
               "source_windows":report["external"], "rates":"fractions", "data_version":report["version"]}
        row.update({k:r[k] for k in ("campaign_id","adset_id","ad_id","content_id","basis","status")})
        for period in ("current", "previous"):
            sample = r[period]
            for field in ("types","objectives","settings","complete","rows","days","partial","reported"):
                row[f"{period}_{field}"] = sample[field]
            row[period+"_unavailable"] = [k for k,v in sample["values"].items() if v is None]
        for k in LABELS:
            row[k] = r["current"]["values"][k]
            row[k+"_previous"] = r["previous"]["values"][k]
            row[k+"_change"] = r["absolute"].get(k)
            row[k+"_change_pct"] = r["percent"].get(k)
        if writer is None:
            writer = csv.DictWriter(result, fieldnames=list(row))
            writer.writeheader()
        writer.writerow({k:safe(v) for k,v in row.items()})
    return result.getvalue().encode("utf-8-sig")


def performance_table(report, level, prefix):
    records = report["levels"][level] + report["levels"]["Total"]
    heading = {"Daily":"Day", "Platforms":"Platform", "Campaigns":"Campaign", "Ad sets":"Ad set",
               "Ads and creative":"Ad", "Ad types":"Ad type"}[level]
    rows = []
    for r in records:
        sample = r["current"]
        row = {heading:r["label"], "Coverage":coverage(sample)}
        if level in ("Campaigns","Ad sets","Ads and creative"):
            row.update({"Status":r["status"] or NA,"Ad type":", ".join(sample["types"]) or NA})
        row.update({name:shown(sample,k) for k,name in LABELS.items()})
        rows.append(row)
    key = f"{prefix}:{level}"
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", key=key+":metrics",
                 column_config={heading:st.column_config.TextColumn(pinned=True)})
    st.download_button("Download Performance Report" if level=="Platforms" else "Download "+level+" CSV",
                       export_csv(report, level), file_name=f"meta-{level.lower().replace(' ','-')}-{report['scope']['end']}.csv",
                       mime="text/csv", key=key+":csv", on_click="ignore")


def dates(base, prefix):
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    end = today - timedelta(days=1)
    custom = (end-timedelta(days=29),end)
    state = "meta-period:"+base
    name, bounds = st.session_state.get(state, (PERIODS[1], custom))
    name = st.radio("Reporting period", PERIODS, index=PERIODS.index(name), horizontal=True, key=prefix+":period")
    if name == PERIODS[-1]:
        bounds = st.date_input("Reporting dates", bounds, max_value=end, key=prefix+":dates")
        if len(bounds) != 2:
            return None
        start,end = bounds
    else:
        start = None if name=="Lifetime" else end-timedelta(days=int(name.split()[1])-1)
    st.session_state[state] = name, bounds
    return {"start":str(start) if start else None, "end":str(end)}


def request(base, filters):
    return call(base+"/meta-ads/performance", "POST", payload=filters, timeout=60)


def filters_for(base, prefix, placement, window):
    # Options come from the period, independent of the user's previous selection.
    options = request(base, window)
    platforms = [placement] if placement else ["",*options["platforms"]]
    columns = st.columns([1.1,2,1.1])
    platform = columns[0].selectbox("Delivery platform", platforms, disabled=bool(placement),
        format_func=lambda x:x.replace("_"," ").title() if x else "All Meta placements", key=prefix+":placement")
    names = {}
    for c in options["campaigns"]:
        name = (c["name"] or "Unnamed campaign").replace("Okoo | ","")
        label = f"{name[:55]} · {(c['status'] or 'Unknown').replace('_',' ').title()}"
        names[c["id"]] = label
    campaigns = columns[1].multiselect("Campaigns", list(names), format_func=names.get,
                                         placeholder="All campaigns",key=prefix+":campaigns")
    kind = columns[2].selectbox("Ad type", ["",*TYPES], format_func=lambda k:k or "All paid ads",key=prefix+":kind")
    filters = dict(window, platform=platform, campaigns=campaigns, kind=kind)
    report = request(base, filters) if platform or campaigns or kind else options
    scope = report["scope"]
    st.session_state["paid-saved:"+base] = (date.fromisoformat(scope["start"]), date.fromisoformat(scope["end"]))
    st.caption(f"{scope['start']} – {scope['end']}  ·  Previous {scope['previous_start']} – {scope['previous_end']}  ·  America/Toronto  ·  CAD")
    return filters, report


def cards(report):
    total = report["levels"]["Total"][0]
    for keys in (("spend","impressions","inline_link_clicks","link_cpc"),
                 ("website_purchases","website_purchase_value","meta_cpa","meta_roas"),
                 ("orders","sales","shop_cpa","shop_roas")):
        for col,k in zip(st.columns(4), keys):
            delta = total["percent"].get(k)
            previous = shown(total["previous"], k)
            col.metric(LABELS[k], shown(total["current"], k), None if delta is None else f"{delta:+.1%}",
                       delta_color="off", border=True, help=f"Previous period {previous}")
    st.caption("* Reported subtotal. N/A means unavailable or incompatible. Meta website purchases and Shopify orders use separate attribution models.")


def chart(report, prefix):
    keys = ("spend","impressions","reach","inline_link_clicks","link_cpc","cpc","website_purchases","sales","website_purchase_value")
    field = st.selectbox("Daily metric", keys, format_func=LABELS.get, key=prefix+":measure")
    scope = report["scope"]
    dates = pd.date_range(scope["start"],scope["end"]).strftime("%Y-%m-%d").tolist()
    series = {"total":{r["id"]:r["current"]["values"][field] for r in report["levels"]["Daily"]}}
    if scope["platform"] != "All Meta placements":
        series = {scope["platform"]:series["total"]}
    elif field != "sales":
        for row in report["daily"]:
            series.setdefault(row["platform"],{})[row["day"]] = row[field]
    fig = go.Figure()
    for name,values in series.items():
        if any(v is not None for v in values.values()):
            fig.add_scatter(x=dates, y=[values.get(d) for d in dates], name=name.replace("_"," ").title(),
                            mode="lines+markers", connectgaps=False, line_color=COLORS.get(name))
    if fig.data:
        fig.update_layout(height=320, margin=dict(l=0,r=10,t=10,b=0), legend_orientation="h",
                          yaxis_title="CAD" if field in MONEY else LABELS[field], hovermode="x unified")
        st.plotly_chart(fig,width="stretch",key=prefix+":daily")
    else:
        st.info("No valid daily values for this metric and selection.")
    st.caption("Gaps indicate missing values. Reach and frequency require a single source observation. Daily totals include reported values only.")
    performance_table(report, "Daily", prefix)


def details(report, prefix):
    tabs = st.tabs(["Daily performance","Campaign performance","Ad sets","Ads and creative","Ad types"])
    with tabs[0]:
        chart(report, prefix)
    for tab,level in zip(tabs[1:], LEVELS[1:]):
        with tab:
            performance_table(report, level, prefix)
            metadata = report["metadata"].get(level, [])
            if level == "Ads and creative" and metadata:
                names = {ad["id"]:ad.get("name") or "Unnamed creative" for ad in metadata}
                selected = st.selectbox("Creative preview", list(names), format_func=names.get, key=prefix+":creative")
                ad = next(a for a in metadata if a["id"]==selected)
                cr = ad.get("creative") or {}
                left,right = st.columns([1,3])
                image = cr.get("image_url") or cr.get("thumbnail_url")
                if image and image.startswith("https://"):
                    left.image(image, width="stretch")
                else:
                    left.caption("No saved preview")
                right.write(names[selected])
                right.caption(ad["kind"]+" · "+ad["basis"])
                right.text(cr.get("body") or cr.get("title") or "No saved copy")
            if level == "Ad types":
                st.caption("A boost requires explicit promotion evidence. Post reuse alone stays unclassified. Paid delivery is counted once by actual placement. Original content and any combined metrics remain in Organic Marketing and Overview.")
            if metadata:
                with st.expander("Settings and identifiers"):
                    st.caption("Latest discovery. Budget and bid amounts use Meta minor currency units.")
                    st.dataframe([{k:json.dumps(v, default=str) if isinstance(v,(list,dict)) else str(v)
                                   for k,v in item.items()} for item in metadata], hide_index=True,
                                 width="stretch",key=prefix+":"+level+":settings")


def analysis(base, report, filters, prefix):
    st.subheader("AI Performance Analysis")
    left,right = st.columns(2)
    level = left.selectbox("Compare", LEVELS, key=prefix+":comparison")
    objective = right.selectbox("Evaluation objective", list(OBJECTIVES), key=prefix+":objective")
    st.caption("Uses aggregate evidence from the selected dates and filters. Groq receives aliases and metrics only. Recommendations are advisory.")
    evidence_key = (base, report["version"], level, objective)
    cache = st.session_state.setdefault("meta-analysis-cache", {})
    label = "Regenerate AI Analysis" if evidence_key in cache else "Generate AI Analysis"
    if st.button(label, type="primary",key=prefix+":generate", disabled=not report["levels"]["Total"][0]["current"]["rows"]):
        try:
            with st.spinner("Analyzing selected performance…"):
                result = call(base+"/meta-ads/performance/analysis", "POST", payload=filters, timeout=90,
                              params={"level":level,"objective":objective,"version":report["version"]})
            if result["version"] == report["version"]:
                cache[evidence_key] = result
                if len(cache) > 24:
                    cache.pop(next(iter(cache)))
        except APIError as exc:
            st.warning(str(exc))
    if evidence_key in cache:
        result = cache[evidence_key]
        for alias,label in result["labels"].items():
            if label != alias:
                st.text(f"{alias} · {label}")
        st.markdown(result["summary"])
        st.caption(f"Generated with {result['model']} · {objective} · {level}")


def availability(report, status, account, prefix):
    with st.expander("Data availability and synchronization"):
        state = account["data"].get("publisher_platform", {})
        st.write(f"Meta import {account['synced_from']} – {account['synced_through']} · Last successful sync {account['synced_at']}")
        st.write(f"Placement import {state.get('start') or NA} – {state.get('end') or NA} · {state.get('state', NA)}")
        for source,dates in report["external"].items():
            st.write(f"{source} · {dates[0]} – {dates[1]}")
        if status.get("runs"):
            latest = status["runs"][0]
            st.caption(f"Latest attempt {latest['finished_at']} · {latest['status']}")
        st.caption("Meta reports by impression date. Shopify uses order creation dates and last non-direct click with last-visit fallback. GA4 paid sessions use campaign tags and cannot establish delivery placement. Ambiguous tags remain unallocated at finer levels.")
        st.caption("Link clicks use inline_link_clicks, separately from all clicks. Engagement rate uses post engagements divided by impressions. Ratios require compatible totals. Estimated margin excludes taxes and current variant costs, before ad and fulfillment costs.")
        if report["flagged"]:
            st.write("Rows where Meta returned more inline link clicks than all clicks")
            st.dataframe(report["flagged"], hide_index=True, key=prefix+":exceptions")
        if report["issues"]:
            st.dataframe(report["issues"], hide_index=True,key=prefix+":reconciliation")
        sample = report["levels"]["Total"][0]["current"]
        st.dataframe([{"Metric":LABELS[k],"Reported rows":n,"Selected delivery rows":sample["rows"]}
                      for k,n in sample["reported"].items()], hide_index=True, key=prefix+":coverage")


def show(base, mode, placement=None):
    prefix = f"paid-meta:{base}:{placement or 'meta'}"
    st.title((placement or "meta").title()+" Ads")
    status = call(base+"/meta-ads/status")
    if not status.get("accounts"):
        st.info("Meta paid reporting is not connected or has no successful import yet. Open Connections & Sync.")
        return
    window = dates(base, prefix)
    if not window:
        st.info("Choose both reporting dates.")
        return
    filters, report = filters_for(base, prefix, placement, window)
    account = next(a for a in status["accounts"] if a["account_id"]==report["scope"]["account_id"])
    sample = report["levels"]["Total"][0]["current"]
    if not sample["complete"]:
        st.warning("Partial date coverage. Only stored observations are available.")
    if report["issues"]:
        st.warning("Placement delivery differs from unbroken rows. Total uses unbroken delivery only.")
    if status.get("runs") and status["runs"][0]["status"]=="failed":
        st.warning("The latest synchronization failed. Showing retained observations.")
    st.subheader("Performance summary")
    cards(report)
    st.subheader("Platform performance")
    performance_table(report,"Platforms",prefix)
    if report["flagged"]:
        st.caption("Meta returned more inline link clicks than all clicks on some ad-days. Both figures are preserved. See Data availability for details.")
    st.subheader("Detailed performance")
    details(report, prefix)
    analysis(base, report, filters, prefix)
    availability(report, status, account, prefix)
