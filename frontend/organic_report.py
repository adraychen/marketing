"""Organic page using the shared dated report and export controls."""
from datetime import date, timedelta
import streamlit as st

from backend.organic_scope import local_day, instagram_period, MEDIA, REACH
from backend.reporting import FIELDS
from backend.organic_observations import OBJECTIVES
from frontend import reporting, views
from frontend.client import call, APIError
from frontend.meta_performance import dates, analysis
from frontend.organic_dashboard import ordered_rows


PUBLICATION_VIEWS = True
ENGAGEMENT_SCOPE = True
SYNC_COVERAGE = True
FACEBOOK_VIEW_SPLIT = True
FACEBOOK_SOCIAL_COVERAGE = True
AUDIENCE_RESPONSE = True

def comparisons(report):
    for r in report["platforms"]:
        prior = next((p for p in report["previous"] if p["Platform"]==r["Platform"]),{})
        for k in FIELDS:
            a,b=r.get(k),prior.get(k)
            coverage=r.get(k+" daily coverage")
            previous_coverage=prior.get(k+" daily coverage")
            comparable = k=="Content published" or (coverage and coverage==previous_coverage and len(set(coverage.split("/")))==1)
            change = a-b if a is not None and b is not None and comparable else None
            yield {"Platform":r["Platform"],"Metric":k,"Current":a,"Previous":b,"Change":change,
                   "Relative change":change/b if change is not None and b else None,"Daily coverage":coverage,"Previous coverage":previous_coverage}


def show(base,org_id,can_edit):
    views.full_report.set(True)
    st.title("Organic Marketing")
    st.subheader("Reporting filters")
    prefix="organic:"+base
    window=dates(base,prefix)
    if not window:
        st.info("Select both reporting dates.")
        return
    route=base+"/content"
    catalog=call(route)
    end=date.fromisoformat(window["end"])
    lifetime=not window["start"]
    platform=st.radio("Organic platform",["All Organic","Meta","Facebook","Instagram","Reddit","Shopify Blog"],horizontal=True,key=prefix+":platform")
    from frontend.organic_data import scoped_items
    start=min([local_day(i.get("published_at")) or end for i in scoped_items(catalog["items"],platform)]+[end]) if lifetime else date.fromisoformat(window["start"])
    st.session_state["paid-saved:"+base]=(max(start,end-timedelta(days=365)),end)
    a,b=st.columns(2)
    recent=a.radio("Content publication",["All publication dates","Published during selected dates"],horizontal=True)== "Published during selected dates"
    snapshots=b.radio("Content performance basis",["Selected Period Performance","Lifetime Performance"],
                      index=int(lifetime),horizontal=True,key=prefix+":basis:"+str(lifetime))=="Lifetime Performance"
    latest=snapshots and b.radio("Lifetime observation",["Through selected end date","Latest available"],horizontal=True)=="Latest available"
    filters=dict(start=str(start),end=str(end),platform=platform,lifetime=lifetime,latest=latest,snapshots=snapshots,recent=recent)
    def read():
        return call(route+"/performance","POST",payload=filters,timeout=100)
    report=read()
    options=report["options"]
    a,b=st.columns([1,2])
    kinds=a.multiselect("Content type",sorted({v[1] for v in options.values()}))
    ids=b.multiselect("Organic content",[k for k,v in options.items() if not kinds or v[1] in kinds],
                      format_func=lambda k:options[k][0]+" · "+k[:8])
    selection={}
    if report.get("suite",{}).get("Distribution"):
        population=report["suite"]["Distribution"]
        with st.expander("Collection, creative and promotion filters"):
            for col,field in zip(st.columns(3),("Collection","Creative","Promotion evidence")):
                selected=col.multiselect(field,sorted({r[field] for r in population}))
                if selected:
                    selection[field]=selected
        if selection:
            chosen={(r["Platform"],r["Platform ID"]) for r in population if all(r[k] in v for k,v in selection.items())}
            ids=[r["Content ID"] for r in report["rows"] if (r["Platform"],r["Platform ID"]) in chosen
                 and (not ids or r["Content ID"] in ids) and (not kinds or r["Content type"] in kinds)]
            if not ids:
                st.info("No matching publications.")
                return
    if kinds or ids:
        filters.update(kinds=kinds,ids=ids)
        report=read()
    scope=report["scope"]
    scope.update(selection)
    previous="Lifetime · no previous period" if lifetime else f"Previous {scope['previous_start']} – {scope['previous_end']}"
    st.caption(f"{start} – {end} · {previous} · America/Toronto · CAD")
    st.caption(f"Account and website activity by source date. Social post detail · {scope['social_detail']} · {scope['cutoff']}")
    slot=reporting.control(prefix)
    rows=report["rows"]
    platforms=report["platforms"]
    if platform in ("Instagram","Meta","All Organic") and not (kinds or ids or recent) and (end-start).days<30:
        from frontend.instagram_report import account
        try:
            response=account(route,start,end,organic=True) or {}
            ig=instagram_period(response.get("insights",[]),start,end)
            reach = [x for x in response.get("insights",[]) if x.get("API metric")=="reach"
                     and x.get("Start")==str(start) and x.get("End")==str(end)]
            if len(reach)==1 and "suite" in report:
                report["suite"]["IG account reach"] = [{"Start (Pacific)":str(start),"End (Pacific)":str(end),
                    "API total reach (unsplit)":reach[0].get("Value"),"Paid reach":reach[0].get("Paid"),
                    REACH:ig.get("Accounts reached"),"Observed UTC":reach[0].get("Observed UTC")}]
            for r in platforms:
                if r["Platform"]=="Instagram" and any(ig.get(k) is not None for k in ("Views","Accounts reached","Interactions")):
                    r.update({MEDIA:ig.get("Views"),REACH:ig.get("Accounts reached"),"Organic account interactions":ig.get("Interactions"),
                              "Metric notes":"Live organic account segment excluded from stored AI evidence."})
        except APIError:
            report["errors"].append("Instagram account insights unavailable.")
    st.subheader("Performance summary")
    if report.get("suite",{}).get("IG account reach"):
        st.caption("Instagram account reach · Direct period measurements in Pacific time. Audiences can overlap.")
        views.table(report["suite"]["IG account reach"])
    for row in report.get("suite",{}).get("Publication views",[]):
        metric = "Combined views" if row["Platform"]=="Facebook" else "IG total views (all surfaces)"
        def reading(k):
            value = row.get(k)
            return ("N/A" if value is None else f"{value:,.0f}") + " · " + row[k+" coverage"]
        st.caption(row["Platform"]+" · "+row["Basis"]+" · "+str(row["Cohort"])+" publications in cohort")
        split = row["Platform"]=="Facebook" and "Paid views" in row
        columns = st.columns(4 if split else 3)
        a,b,c=columns[0],columns[1],columns[-1]
        a.metric("Published reels",row["Published reels"] if row["Published reels"] is not None else "N/A",border=True)
        b.metric("Organic views",reading("Organic views"),border=True)
        c.metric(metric,reading(metric),border=True)
        if split:
            columns[2].metric("Paid views",reading("Paid views"),border=True)
            if row.get("Paid source"):
                st.caption(f"{row['Paid source']} · Last paid reading {row['Last paid UTC']}")
            if row.get("Source differences"):
                st.caption(f"Meta reported different combined and split totals for {row['Source differences']} publications. No difference was allocated. See View reconciliation in Distribution.")
        if row.get("Combined or all-surface API UTC"):
            st.caption(metric+" · Graph API · Last reading "+row["Combined or all-surface API UTC"])
        if row["Organic source"]:
            st.caption(row["Organic source"]+" · Last organic reading "+str(row["Last reading UTC"])+
                       " · Coverage is measured publications / cohort. Partial values are subtotals."+
                       (" CSV supplies missing lifetime readings only." if "CSV" in row["Organic source"] else ""))
    suite = report.get("suite",{})
    if suite.get("Audience response"):
        st.caption("Audience response · Organic and paid activity. Rates use matched readings and exclude shares and saves.")
        for entry in suite["Audience response"]:
            fb = entry["Platform"]=="Facebook"
            count = "Reactions + comments (excluding shares)" if fb else "IG all-surface likes + comments (excluding shares and saves)"
            rate = "Combined rate excluding shares (%)" if fb else "IG all-surface rate excluding shares and saves (%)"
            value = "N/A" if entry[count] is None else f"{entry[count]:,.0f}"
            pct = "N/A" if entry[rate] is None else f"{entry[rate]:.2f}%"
            st.caption(f"{count} · {value} ({entry[count+' coverage']}) · {rate} · {pct} ({entry['Rate coverage']})")
            if fb:
                exact = [r for r in suite.get("Page Viewers",[]) if r["Exact selection"]]
                number = f"{exact[0]['Page Viewers (combined)']:,.0f}" if len(exact)==1 else "N/A"
                st.caption(f"Page Viewers (combined) · {number} · Full Page, Pacific dates, 1, 7 or 28 days only. Publication Viewers coverage {entry['Publication Viewers coverage']}. Viewers are unique within each reading.")
                if suite.get("Page Viewers"):
                    with st.expander("Facebook Page Viewers by reporting window"):
                        views.table(suite["Page Viewers"])
            else:
                st.caption("Instagram totals can include Facebook delivery. Instagram-only paid views and combined engagement rate are N/A. Shares and saves have unverified distribution.")
        views.table(suite["Audience response"])
    engagement = report.get("suite",{}).get("Engagement summary",[])
    if engagement:
        st.caption("Organic social interactions · Instagram API net interactions exclude ads. Facebook reactions, comments and shares include any paid activity. Likes include care and are already counted in reactions. Clicks are separate. Partial counts are subtotals.")
        for x in engagement:
            n = x["Organic interactions"]
            rate = x["Calculated organic rate by views (%)"]
            st.caption(x["Platform"]+" · Organic interactions "+("N/A" if n is None else str(n))+
                       " ("+x["Organic interactions coverage"]+") · Calculated by views "+
                       ("N/A" if rate is None else f"{rate:.2f}%")+" · Matched "+x["Rate coverage"])
            if x["Platform"]=="Facebook" and "Combined social interactions" in x:
                for key in ("Combined reactions","Combined comments","Combined shares","Combined social interactions"):
                    value = x[key]
                    label = "N/A" if value is None else str(value)
                    origin = f" · {x[key+' source']} · {x[key+' latest UTC']}" if value is not None else ""
                    title = "Total Social Interactions (Organic + Paid)" if key=="Combined social interactions" else key
                    st.caption(f"{title} · {label} ({x[key+' coverage']}){origin}")
                st.caption("Facebook organic and paid interactions are unavailable separately. Complete social totals exclude clicks and saves.")
        views.table(engagement)
        st.caption("Rates use matched observations only. Content reach has no verified organic split. CSV reach is unsplit. Reach is never added or subtracted. Independent shares and saves have unverified scope.")
    kpis=list(comparisons(report))
    visible=[r for r in kpis if r["Current"] is not None]
    columns=st.columns(3)
    for i,r in enumerate(visible):
        v=r["Current"]
        label=r["Metric"]
        formatted=f'{v:.2%}' if label=="Engagement rate" else f'${v:,.2f}' if label=="Shopify revenue" else f'{v:,.0f}'
        columns[i%3].metric(r["Platform"]+" · "+label,formatted,border=True,help="Previous "+str(reporting.clean(r["Previous"])))
    if not visible:
        st.info("No verified activity metrics for these filters.")
    if platform=="Meta":
        totals=combined(platforms)
        matches=sum(bool(r.get("Matching copy on other platform")) for r in report["period"] if r.get("Published in period"))
        st.caption("Meta counts platform publications. "+str(matches//2)+" same-copy pairs published in range. "
                   "Identical captions do not establish identical media. Unique audiences are never added.")
        views.table(totals)
    st.subheader("Platform performance")
    views.table(platforms)
    st.caption("Facebook Page plays require three seconds or nearly the whole clip. Search impressions and Instagram views use separate definitions. N/A indicates missing or incompatible measurements.")
    if report.get("observed_summary"):
        st.caption("Post measurements by basis · coverage counts publications with a value. Observed spans may differ. These subtotals overlap account metrics.")
        views.table(report["observed_summary"])
    if not lifetime:
        with st.expander("Previous-period comparisons"):
            views.table([r for r in kpis if r["Current"] is not None or r["Previous"] is not None])
    if report.get("suite"):
        from frontend import reels
        show_reels=reels.show
        if not getattr(reels,"FACEBOOK_VIEW_SPLIT",False):
            from runpy import run_path
            show_reels=run_path(reels.__file__)["show"]
        show_reels(report,route,can_edit)
    st.subheader("Detailed performance")
    st.caption("Combined includes paid delivery. Period counters show observed net changes only, from publication or the first observation in range. Partial spans exclude unobserved time. Website and enquiry dates follow the selected period.")
    detail=ordered_rows(rows)
    if report.get("coverage"):
        with st.expander("Observation coverage and age comparisons"):
            st.caption("Only exact checkpoints measure a full window. Earlier readings show partial progress only. Daily rates use elapsed hours, including partial days.")
            views.table(report["checkpoints"])
            views.table(report["coverage"])
        with st.expander("Citizen references, formats and caption themes"):
            st.caption("Selected-period observed subtotals by platform. References and themes are extracted from captions. A caption match does not prove a shared creative.")
            for group in ("products","formats","themes"):
                views.table(report[group],widget_key=prefix+":"+group)
        with st.expander("Business objectives and measurement rules"):
            views.table(definitions())
    views.table([{k:v for k,v in r.items() if k!="Full caption"} for r in detail])
    if rows:
        with st.expander("Full captions and publication details"):
            selected=st.selectbox("Inspect content",range(len(rows)),format_func=lambda i:rows[i]["Content"]+" · "+rows[i]["Content ID"][:8])
            st.text(rows[selected]["Full caption"])
            st.text(rows[selected].get("URL") or "N/A")
    if platform=="Instagram":
        from frontend.instagram_report import register
        raw=st.session_state.get("reposts:"+route)
        if isinstance(raw,bytes):
            views.table([{k:r[k] for k in ("Repost","Date")} for r in register(raw,start,end)])
    st.button("Compare post and Reel performance",on_click=st.session_state.update,
              args=({f"nav:{org_id}":"Reports & AI Insights",f"report:{org_id}":"Content performance"},))
    reporting.boosts(report["linked"])
    daily=reporting.trends(report["values"],start,end,lifetime,prefix,scope["basis"])
    st.subheader("Customer enquiries and tracked links")
    from frontend.enquiries import tools
    commerce={}
    if can_edit and platform in ("Facebook","Instagram","Meta","All Organic"):
        try:
            commerce=call(base+"/commerce",params={"start":str(max(start,end-timedelta(days=365))),"end":str(end)})
        except APIError:
            st.warning("Link register unavailable.")
    tools(base,catalog["items"],ids[0] if len(ids)==1 else None,platform,start,end,can_edit,commerce)
    if report.get("suite",{}).get("Reel performance"):
        st.caption("For video recommendations choose Reels under Compare. This uses lifetime readings at the social cutoff and selected-date business outcomes.")
    analysis(base,report,filters,prefix,organic=True)
    with st.expander("Data availability and synchronization"):
        st.caption("Worker scans check due posts hourly. Full imports run daily. Skipped attempts are separate from processed runs. Stale after 3 hours for scans or 48 hours for daily imports. Legacy Shopify sessions are separate from Website Visits.")
        views.table(report["sources"])
        batches = report.get("suite",{}).get("CSV batches",[])
        for name in ("facebook","instagram"):
            active = next((b for b in batches if b["Platform"]==name and not b["Reversed"]),None)
            if active:
                st.caption(f"{name.title()} manual CSV · Latest active import {active['Imported']} · Observed {active['Lifetime as of']} · {active['Rows']} rows · {active.get('Refresh status','Check date')}. Historical reports still apply the selected cutoff.")
        if report.get("availability"):
            st.caption("Latest field checks through the selected end. Earlier successful readings remain available with their original times.")
            views.table(report["availability"])
        for error in report["errors"]:
            st.warning(error)
        for name in ("GA4","Shopify"):
            cutoffs=sorted({r[name+" import coverage"] for r in platforms if r.get(name+" import coverage")})
            if cutoffs:
                st.caption(name+" import coverage · "+", ".join(cutoffs))
        st.caption("Only confirmed organic segments count toward organic totals. Unsplit performance is labelled Combined. Instagram account insights require 30 days or fewer. Reddit imports are unavailable. Shopify uses uniquely tagged last visits. Unmatched orders remain in Overview. Changes require comparable coverage.")
    sheets=build_sheets(report,daily,kpis,detail)
    reporting.download(slot,"organic",scope,sheets,reporting.cached(base,report["version"]))
    if platform in ("All Organic","Facebook","Shopify Blog") and st.checkbox("Open existing content tools",key="organic-tools:"+base):
        from frontend.content_marketing import show_content_marketing
        name=platform if platform!="All Organic" else st.radio("Content tools platform",["Facebook","Shopify Blog"],horizontal=True)
        show_content_marketing(base,"facebook" if name=="Facebook" else "shopify",dates=(start,end),latest=latest)


def definitions():
    return [{"Objective":key,"Definition":value} for key,value in OBJECTIVES.items()] + [
        {"Objective":"Period", "Definition":"Net change between in-range observations or from publication for new posts. Missing boundaries are excluded. Declining counters are not activity."},
        {"Objective":"Lifetime", "Definition":"Latest successful value per metric at cutoff. Website and sales evidence uses selected dates."},
        {"Objective":"Windows", "Definition":"Only Exact measures the entire window. Earlier observations are partial. Rates per day use actual elapsed seconds / 86400."},
        {"Objective":"Scope", "Definition":"Combined includes paid. Never add it to paid or organic. Reach and unique viewers are non-additive. N/A means unavailable or incompatible."}]


def combined(platforms):
    output=[]
    for label in ("Content published","Verified organic enquiries","Tagged sessions","Shopify orders","Shopify revenue"):
        observed=[r[label] for r in platforms if r.get(label) is not None]
        output.append({"Platform":"Total reported","Metric":label,"Current":sum(observed) if observed else None,
                       "Platform coverage":f"{len(observed)}/{len(platforms)}"})
    return output


def build_sheets(report,daily,kpis=None,detail=None):
    platforms=report["platforms"]
    if detail is None:
        detail=ordered_rows(report["rows"])
    if kpis is None:
        kpis=list(comparisons(report))
    def subset(keys):
        return [{k:r.get(k) for k in keys} for r in platforms]
    summary=combined(platforms)
    sheets={"Performance summary":kpis+summary,"Platforms":platforms,"Content":detail,"Daily":daily,
            "Previous period":report["previous"],"Previous content":report["old"],
            "Enquiries and links":report["links"]+subset(["Platform","Verified organic enquiries","Enquiry basis"]),
            "Shopify attribution":subset(["Platform","Shopify orders","Shopify revenue","Shopify method","Shopify attribution"]),
            "Boost comparison":report["linked"],"Source status":report["sources"]+[{"Warning":w} for w in report["errors"]],
            "Metric definitions":subset(["Platform","Metric notes","Visibility definition","GA4 method","Shopify method","Social coverage"])}
    if report.get("period") is not None:
        def reader_rows(rows):
            first = ("Platform","Content","Content type","Publication date (UTC)","Observed at (UTC)",
                     "Data status","Published in period","Age at observation (days)",MEDIA,
                     "Combined views","Views per day","Combined Views per day","Engagements per day",
                     "Total engagements","Engagement rate","Combined reactions","Combined link clicks",
                     "Tagged sessions","Verified organic enquiries","Shopify orders","Shopify revenue","Platform ID")
            return [{**{k:r.get(k) for k in first}, **{k:v for k,v in r.items()
                     if not k.startswith(("Discovery ","Post insights ","Graph API","Reporting policy","Source "))
                     and k not in ("Full caption","Content ID")}} for r in rows]
        sheets["Matching captions"]=[{"Facebook ID":r["Platform ID"],"Instagram ID":r["Matching copy on other platform"],
                    "Publication (UTC)":r["Publication date (UTC)"],"Caption":r["Full caption"],
                    "Evidence":"Same normalized caption within 24 hours. Media identity unverified."}
                    for r in report["period"] if r["Platform"]=="Facebook" and r.get("Matching copy on other platform")]
        sheets["Content identifiers"]=[{k:r.get(k) for k in ("Platform","Platform ID","Content ID","URL","Full caption",
                    "Source object","Source metrics","Reporting policy","Graph API version")} for r in report["lifetime_rows"]]
        sheets["Previous content"]=reader_rows(report["old"])
        sheets.update({"API field availability":report["availability"],"Post subtotals":report["observed_summary"],"Lifetime snapshots":report["timeline"],
                       "Selected period":reader_rows(report["period"]),"Lifetime through end":reader_rows(report["lifetime_rows"]),
                       "Observation windows":report["checkpoints"],"Metric coverage":report["coverage"],
                       "Citizen references":report["products"],"Creative formats":report["formats"],
                       "Caption themes":report["themes"],"Objectives":definitions(),
                       "GA4 attribution":subset(["Platform","Tagged sessions","GA4 purchases","GA4 revenue","GA4 import coverage","GA4 method"]),
                       "Traffic and enquiries":[{k:r.get(k) for k in ("Platform","Platform ID","Content","Tagged sessions",
                            "Verified organic enquiries","Qualified leads","Organic messaging conversations","Shopify orders","Shopify revenue")}
                            for r in report["period"]]})
    sheets.update(report.get("suite",{}))
    return sheets
