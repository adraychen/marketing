"""Shared Streamlit surface for Meta, Facebook and Instagram paid delivery."""
import csv
from datetime import date, datetime, timedelta
from io import StringIO
import json
from zoneinfo import ZoneInfo

import pandas as pd
from frontend import reporting, meta_account_filter
import streamlit as st

from backend.meta_analysis import OBJECTIVES
from backend.meta_performance import LEVELS, TYPES
from frontend.client import APIError, call

from backend.metrics import PERIODS, completed_window
LABELS = {
    "enquiries":"Verified product enquiries", "qualified_leads":"Qualified leads",
    "spend":"Spend", "impressions":"Impressions", "inline_link_clicks":"Link clicks", "link_cpc":"Cost per link click",
    "website_purchases":"Meta purchases", "website_purchase_value":"Meta purchase value", "meta_cpa":"Meta cost per purchase",
    "meta_roas":"Meta ROAS", "orders":"Shopify paid orders", "sales":"Shopify paid sales", "shop_cpa":"Shopify cost per order",
    "shop_roas":"Shopify ROAS", "cpm":"CPM", "reach":"Reach", "frequency":"Frequency", "clicks":"All clicks",
    "ctr":"All-click CTR", "link_ctr":"Link CTR", "cpc":"Cost per all click", "landing":"Landing page views",
    "visits":"GA4 visits", "reactions":"Reactions", "comments":"Comments", "shares":"Shares", "saves":"Saves",
    "engagement":"Post engagement", "profile":"Profile visits", "engagement_rate":"Engagement rate",
    "cpe":"Cost per engagement", "leads":"Leads", "cpl":"Cost per lead", "new_customers":"New customers",
    "newsletter":"Newsletter sign-ups", "registrations":"Registrations", "carts":"Website adds to cart",
    "checkouts":"Website checkouts started", "product_views":"Website content views",
    "messaging":"Messaging conversations started", "video":"Video views", "gross_margin":"Estimated margin before ad costs",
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


def export_rows(report, level):
    for r in report["levels"][level] + report["levels"]["Total"]:
        scope = report["scope"]
        row = {**scope, "level":level, "item":r["label"], "platform":r["id"] if level=="Platforms" and r["id"]!="Total" else scope["platform"],
               "attribution":"Meta website purchase by conversion date / Shopify last non-direct click with last visit fallback / GA4 paid sessions",
               "source_windows":report["external"], "rates":"fractions", "data_version":report["version"]}
        if level=="Daily" and r["id"]!="Total" and scope["previous_start"]:
            row["previous_date"]=str(date.fromisoformat(scope["previous_start"])+(date.fromisoformat(r["id"])-date.fromisoformat(scope["start"])))
        row["account_id"] = r.get("account_id") or scope["account_id"]
        row.update({k:r[k] for k in ("campaign_id","adset_id","ad_id","content_id","basis","status")})
        for period in ("current", "previous"):
            sample = r[period]
            for field in ("types","objectives","settings","complete","rows","days","partial","reported"):
                row[f"{period}_{field}"] = sample[field]
            row[period+"_verified_period_metrics"] = sample.get("period_verified", [])
            row[period+"_unavailable"] = [k for k,v in sample["values"].items() if v is None]
        for k in labels_for(report,level):
            row[k] = r["current"]["values"][k]
            row[k+"_previous"] = r["previous"]["values"][k]
            row[k+"_change"] = r["absolute"].get(k)
            row[k+"_change_pct"] = r["percent"].get(k)
        yield row


def export_csv(report,level):
    result = StringIO(newline="")
    writer = None
    for row in export_rows(report,level):
        if writer is None:
            writer = csv.DictWriter(result, fieldnames=list(row))
            writer.writeheader()
        writer.writerow({k:safe(v) for k,v in row.items()})
    return result.getvalue().encode("utf-8-sig")


def performance_table(report, level, prefix):
    records = report["levels"][level] + report["levels"]["Total"]
    heading = {"Accounts":"Advertising account", "Daily":"Day", "Platforms":"Platform", "Campaigns":"Campaign", "Ad sets":"Ad set",
               "Ads and creative":"Ad", "Ad types":"Ad type","Creative formats":"Format"}[level]
    rows = []
    for r in records:
        sample = r["current"]
        row = {heading:r["label"], "Coverage":coverage(sample)}
        if level in ("Campaigns","Ad sets","Ads and creative"):
            row.update({"Account ID":r.get("account_id") or NA,"Status":r["status"] or NA,"Ad type":", ".join(sample["types"]) or NA})
        row.update({name:shown(sample,k) for k,name in labels_for(report,level).items()})
        rows.append(row)
    key = f"{prefix}:{level}"
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", key=key+":metrics",
                 column_config={heading:st.column_config.TextColumn(pinned=True)})


def dates(base, prefix):
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    end = today - timedelta(days=1)
    custom = (end-timedelta(days=29),end)
    state = "meta-period:"+base
    if prefix.startswith("organic:") and st.session_state.get("organic-window:"+base):
        st.session_state[state] = PERIODS[-1],st.session_state.pop("organic-window:"+base)
    name, bounds = st.session_state.get(state, (PERIODS[1], custom))
    name = st.radio("Reporting period", PERIODS, index=PERIODS.index(name), horizontal=True, key=prefix+":period")
    if name == PERIODS[-1]:
        bounds = st.date_input("Reporting dates", bounds, min_value=date(2000,1,1), max_value=end, key=prefix+":dates")
        if len(bounds) != 2:
            return None
        start,end = bounds
    else:
        start,end = completed_window(name,today)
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
    def choose(column,level,field,parents):
        items = {r["id"]:(r.get("name") or "Unnamed")[:52]+" · "+r["id"] for r in options["metadata"][level]
                 if not parents or r.get(field) in parents}
        return column.multiselect(level,list(items),format_func=items.get,key=prefix+":"+level)
    a,b = st.columns(2)
    sets = choose(a,"Ad sets","campaign_id",campaigns)
    ads = choose(b,"Ads and creative","adset_id" if sets else "campaign_id",sets or campaigns)
    filters = dict(window, ads=ads,adsets=sets,platform=platform, campaigns=campaigns, kind=kind)
    report = request(base, filters) if platform or campaigns or kind or ads or sets else options
    scope = report["scope"]
    if window["start"]:
        st.session_state["paid-saved:"+base] = (date.fromisoformat(scope["start"]), date.fromisoformat(scope["end"]))
    previous = f"Previous {scope['previous_start']} – {scope['previous_end']}" if scope["previous_start"] else "Lifetime · no previous period"
    st.caption(f"{scope['start']} – {scope['end']}  ·  {previous}  ·  America/Toronto  ·  CAD")
    if scope.get("delivery_through") and scope["delivery_through"]<scope["end"]:
        st.warning(f"Meta delivery synchronized through {scope['delivery_through']} Toronto. Later requested dates are pending. Starred rates cover reported delivery only.")
    st.caption("Delivery dates include older ads. Creation dates, when reported, appear under Settings and identifiers.")
    return filters, report


ACCOUNT_REACH_CARDS = True
PERIOD_PURCHASE_EVIDENCE = True
PRIMARY_CLEANUP = True
DELIVERY_CUTOFF = True


def labels_for(report, level="Total"):
    if report["scope"]["account_id"]!="all" or level=="Accounts":
        return LABELS
    return {k:v for k,v in LABELS.items() if k not in ("reach","frequency") or
            any(r[period]["values"].get(k) is not None for r in report["levels"][level]
                for period in ("current","previous"))}


def cards(report):
    total = report["levels"]["Total"][0]
    for keys in (("spend","impressions","inline_link_clicks","link_cpc"),
                 ("clicks","ctr","link_ctr","cpc","cpm"),
                 ("reach","frequency"),
                 ("website_purchases","website_purchase_value","meta_cpa","meta_roas"),
                 ("orders","sales","shop_cpa","shop_roas")):
        keys=[k for k in keys if k in labels_for(report)]
        if not keys:
            continue
        for col,k in zip(st.columns(len(keys)), keys):
            delta = total["percent"].get(k)
            previous = shown(total["previous"], k)
            col.metric(LABELS[k], shown(total["current"], k), None if delta is None else f"{delta:+.1%}",
                       delta_color="off", border=True, help=definition(k) if k in ("reach","frequency","clicks","inline_link_clicks") else f"Previous period {previous}")
    if report["scope"]["account_id"] == "all":
        st.caption("Estimated reach by account · " + " · ".join(
            r["label"] + " " + shown(r["current"], "reach") for r in report["levels"]["Accounts"]))
    st.caption("* Reported subtotal. N/A means unavailable or incompatible. Meta website purchases and Shopify orders use separate attribution models.")


def chart(report,prefix):
    scope = report["scope"]
    start,end = date.fromisoformat(scope["start"]),date.fromisoformat(scope["end"])
    labels=labels_for(report,"Daily")
    values = {label:{} for label in labels.values()}
    for r in report["levels"]["Daily"]:
        for key,label in labels.items():
            values[label][r["id"]] = r["current"]["values"][key]
            if scope["previous_start"]:
                before = date.fromisoformat(r["id"])-(end-start)-timedelta(days=1)
                values[label][str(before)] = r["previous"]["values"][key]
    placements = {}
    if scope["platform"]=="All Meta placements":
        for row in report["daily"]:
            for key,label in labels.items():
                if key not in ("sales","orders","visits","enquiries"):
                    placements.setdefault(label,{}).setdefault(row["platform"],{})[row["day"]]=row[key]
    reporting.trends(values,start,end,not scope["previous_start"],prefix,scope["reporting_basis"],placements)
    performance_table(report, "Daily", prefix)


def details(report, prefix):
    tabs = st.tabs(list(LEVELS[1:]))
    for tab,level in zip(tabs, LEVELS[1:]):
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


def analysis(base, report, filters, prefix, organic=False):
    from backend.reporting import COMPARISONS
    st.subheader("AI Performance Analysis")
    left,right = st.columns(2)
    choices=LEVELS
    if organic:
        # Streamlit may retain an older imported backend module across a rolling release.
        choices=[name for name in COMPARISONS if name!="Reels"]
        if report.get("suite",{}).get("Reel performance"):
            choices.insert(1,"Reels")
    level = left.selectbox("Compare", choices, key=prefix+":comparison")
    objective = right.selectbox("Evaluation objective", [k for k in OBJECTIVES if k!="Acquisition"], key=prefix+":objective")
    st.caption("Uses aggregate evidence from the selected dates and filters. Groq receives aliases and metrics only. Recommendations are advisory.")
    evidence_key = (base, report["version"], level, objective)
    cache = st.session_state.setdefault("meta-analysis-cache", {})
    label = "Regenerate AI Analysis" if evidence_key in cache else "Generate AI Analysis"
    if st.button(label, type="primary",key=prefix+":generate", disabled=not (report["rows"] if organic else report["levels"]["Total"][0]["current"]["rows"])):
        try:
            with st.spinner("Analyzing selected performance…"):
                result = call(base+("/content" if organic else "/meta-ads")+"/performance/analysis", "POST", payload=filters, timeout=90,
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


def availability(report, status, accounts, prefix):
    with st.expander("Data availability and synchronization"):
        for account in accounts:
            st.write("Account " + account["account_id"])
            latest = next((s for s in status.get("runs", []) if s["account_id"] == account["account_id"]), {})
            if latest:
                st.caption(f"Latest attempt {latest['finished_at']} · {latest['status']}")
            if account["data"].get("review"):
                st.write("Excluded pending review", account["data"]["review"])
            state = account["data"].get("publisher_platform", {})
            st.write(f"Meta import {account['synced_from']} – {account['synced_through']} · Last successful sync {account['synced_at']}")
            st.write(f"Placement import {state.get('start') or NA} – {state.get('end') or NA} · {state.get('state', NA)}")
        for source,dates in report["external"].items():
            st.write(f"{source} · {dates[0]} – {dates[1]}")

        st.caption("Meta reports website purchases by conversion date under the ad set attribution window. Shopify uses order creation dates and last non-direct click with last-visit fallback. GA4 paid sessions use campaign tags and cannot establish delivery placement. Ambiguous tags remain unallocated at finer levels.")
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
    st.subheader("Reporting filters")
    window = dates(base, prefix)
    if not window:
        st.info("Choose both reporting dates.")
        return
    window["account_id"] = meta_account_filter.choose(base, mode)
    if window["account_id"] and not any(a["account_id"]==window["account_id"] for a in status["accounts"]):
        st.info("No successful import for this account yet.")
        return
    selected = window.copy()
    if window["start"] and st.radio("Performance basis",["Selected period","Lifetime delivery"], horizontal=True,key=prefix+":basis")=="Lifetime delivery":
        window["start"]=None
        if st.radio("Lifetime observation",["Through selected end date","Latest available"],horizontal=True,key=prefix+":cutoff")=="Latest available":
            window["end"]=str(datetime.now(ZoneInfo("America/Toronto")).date()-timedelta(days=1))
    prefix += ":" + (window["account_id"] or "all")
    filters, report = filters_for(base, prefix, placement, window)
    slot = reporting.control(prefix)
    accounts = [a for a in status["accounts"] if not window["account_id"] or a["account_id"]==window["account_id"]]
    if report.get("missing_accounts"):
        st.warning("No successful import for " + ", ".join(report["missing_accounts"]))
    sample = report["levels"]["Total"][0]["current"]
    if not sample["complete"]:
        st.warning("Partial date coverage. Only stored observations are available.")
    if report["scope"].get("classification_note"):
        amount = report["scope"].get("unclassified_spend_cad")
        display = "N/A" if amount is None else f"CAD {amount:,.2f}"
        st.warning(f"Unclassified spend before the ad type filter is {display}. Verified boost spend may be incomplete.")
    if report["issues"]:
        st.warning("Placement delivery differs from ad totals. Check reconciliation before comparing platforms.")
    for account in accounts:
        latest = next((s for s in status.get("runs", []) if s["account_id"] == account["account_id"]), {})
        if latest.get("status") == "failed":
            st.warning(f"Latest sync failed for {account['account_id']}. Showing retained observations.")
    st.subheader("Performance summary")
    cards(report)
    st.subheader("Platform performance")
    performance_table(report,"Platforms",prefix)
    if report["flagged"]:
        st.caption("Meta returned more inline link clicks than all clicks on some ad-days. Both figures are preserved. See Data availability for details.")
    st.subheader("Detailed performance")
    details(report, prefix)
    from frontend.enquiries import paid_tools
    linked = report.get("linked",[])
    reporting.boosts(linked)
    chart(report,prefix)
    links = paid_tools(base,report,prefix)
    analysis(base, report, filters, prefix)
    availability(report, status, accounts, prefix)
    scope = dict(report["scope"], selected_dates=selected,source="Meta Ads, Shopify, GA4",version=report["version"])
    levels = {k:list(export_rows(report,k)) for k in (*LEVELS,"Daily")}
    totals = levels["Platforms"][-1]
    sheets = {"Performance summary":[totals], "Account coverage": report.get("accounts", []),
              "Ad delivery":report.get("delivery", []), **levels, "Daily placements":report["daily"],
              **{k+" settings":v for k,v in report["metadata"].items()},
              "Previous period":[{"Metric":v,"Current":totals[k],"Previous":totals[k+"_previous"],
                                  "Change":totals[k+"_change"],"Relative change":totals[k+"_change_pct"]} for k,v in labels_for(report).items()],
              "Enquiries and links":links+[{"Day":r["item"],"Verified paid enquiries":r["enquiries"]} for r in levels["Daily"]],
              "Shopify attribution":[{k:r[k] for k in ("item","orders","sales","orders_previous","sales_previous","current_partial","attribution")} for r in levels["Platforms"]],
              "Boost comparison":linked,"Reconciliation":report["issues"]+report["flagged"],
              "Availability and definitions":[{"Key":k,"Metric":v,"Reported rows":sample["reported"].get(k),
                  "Definition":definition(k)} for k,v in LABELS.items()]}
    reporting.download(slot,(placement or "meta")+"-ads",scope,sheets,reporting.cached(base,report["version"]))

def definition(key):
    from backend.meta_performance import RATES,ACTIONS
    if key in RATES:
        return " / ".join(RATES[key])+(" × 1000" if key=="cpm" else "")
    return {"reach":"Estimated people reached for the selected period. Meta does not provide deduplicated reach across these accounts. Select one account for reach and frequency. Unsupported periods show N/A.",
            "frequency":"Impressions divided by estimated reach for the same dates and audience. Never summed.",
            "clicks":"Meta clicks (all), including interactions with the ad.",
            "inline_link_clicks":"Meta link clicks to destinations on or off Meta. This is separate from outbound clicks.",
            "orders":"Shopify eligible attributed orders","sales":"Shopify attributed revenue CAD",
            "visits":"GA4 paid sessions","enquiries":"Verified paid conversations by Toronto enquiry date",
            "qualified_leads":"Qualification unavailable","newsletter":"No verified signup feed",
            "new_customers":"No verified first-order feed","gross_margin":"Before ad and fulfillment costs",
            "website_purchases":"Meta website pixel purchases by conversion date",
            "website_purchase_value":"Meta website pixel value CAD"}.get(key,"Meta · "+ACTIONS.get(key,key))
