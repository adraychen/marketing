"""Organic page using the shared dated report and export controls."""
from datetime import date, timedelta
import streamlit as st

from backend.organic_scope import local_day, instagram_period, MEDIA, REACH
from backend.reporting import FIELDS
from frontend import reporting, views
from frontend.client import call, APIError
from frontend.meta_performance import dates, analysis
from frontend.organic_dashboard import ordered_rows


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
    start=min([local_day(i.get("published_at")) or end for i in catalog["items"]]+[end]) if lifetime else date.fromisoformat(window["start"])
    st.session_state["paid-saved:"+base]=(start,end)
    platform=st.radio("Organic platform",["All Organic","Facebook","Instagram","Reddit","Shopify Blog"],horizontal=True,key=prefix+":platform")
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
    if kinds or ids:
        filters.update(kinds=kinds,ids=ids)
        report=read()
    scope=report["scope"]
    previous="Lifetime · no previous period" if lifetime else f"Previous {scope['previous_start']} – {scope['previous_end']}"
    st.caption(f"{start} – {end} · {previous} · America/Toronto · CAD")
    st.caption(f"Account and website activity by source date. Social post detail · {scope['social_detail']} · {scope['cutoff']}")
    slot=reporting.control(prefix)
    rows=report["rows"]
    platforms=report["platforms"]
    if platform in ("Instagram","All Organic") and not (kinds or ids or recent) and (end-start).days<30:
        from frontend.instagram_report import account
        try:
            response=account(route,start,end,organic=True) or {}
            ig=instagram_period(response.get("insights",[]),start,end)
            for r in platforms:
                if r["Platform"]=="Instagram" and any(ig.get(k) is not None for k in ("Views","Accounts reached","Interactions")):
                    r.update({MEDIA:ig.get("Views"),REACH:ig.get("Accounts reached"),"Organic account interactions":ig.get("Interactions"),
                              "Metric notes":"Live organic account segment excluded from stored AI evidence."})
        except APIError:
            report["errors"].append("Instagram account insights unavailable.")
    st.subheader("Performance summary")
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
    st.subheader("Platform performance")
    views.table(platforms)
    st.caption("Facebook Page plays require three seconds or nearly the whole clip. Search impressions and Instagram views use separate definitions. N/A indicates missing or incompatible measurements.")
    if not lifetime:
        with st.expander("Previous-period comparisons"):
            views.table([r for r in kpis if r["Current"] is not None or r["Previous"] is not None])
    st.subheader("Detailed performance")
    st.caption("Combined values include organic and paid delivery. Post lifetime measurements use one verified observation per metric. Daily post activity cannot be inferred from snapshots.")
    detail=ordered_rows(rows)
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
    if can_edit and platform in ("Facebook","Instagram","All Organic"):
        try:
            commerce=call(base+"/commerce",params={"start":str(max(start,end-timedelta(days=365))),"end":str(end)})
        except APIError:
            st.warning("Link register unavailable.")
    tools(base,catalog["items"],ids[0] if len(ids)==1 else None,platform,start,end,can_edit,commerce)
    analysis(base,report,filters,prefix,organic=True)
    with st.expander("Data availability and synchronization"):
        views.table(report["sources"])
        for error in report["errors"]:
            st.warning(error)
        st.caption("Only confirmed organic segments are included. Instagram account insights require 30 days or fewer. Reddit imports are unavailable. Shopify uses uniquely tagged last visits. Unmatched orders remain in Overview. Changes require comparable coverage.")
    def subset(keys):
        return [{k:r.get(k) for k in keys} for r in platforms]
    summary=[]
    for label in ("Content published","Verified organic enquiries","Shopify orders","Shopify revenue"):
        observed=[r[label] for r in platforms if r.get(label) is not None]
        if observed:
            summary.append({"Platform":"Total reported","Metric":label,"Current":sum(observed),
                            "Platform coverage":f"{len(observed)}/{len(platforms)}"})
    sheets={"Performance summary":kpis+summary,"Platforms":platforms,"Content":detail,"Daily":daily,
            "Previous period":report["previous"],"Previous content":report["old"],
            "Enquiries and links":report["links"]+subset(["Platform","Verified organic enquiries","Enquiry basis"]),
            "Shopify attribution":subset(["Platform","Shopify orders","Shopify revenue","Shopify method","Shopify attribution"]),
            "Boost comparison":report["linked"],"Source status":report["sources"]+[{"Warning":w} for w in report["errors"]],
            "Metric definitions":subset(["Platform","Metric notes","Visibility definition","GA4 method","Shopify method","Social coverage"])}
    reporting.download(slot,"organic",scope,sheets,reporting.cached(base,report["version"]))
    if platform in ("All Organic","Facebook","Shopify Blog") and st.checkbox("Open existing content tools",key="organic-tools:"+base):
        from frontend.content_marketing import show_content_marketing
        name=platform if platform!="All Organic" else st.radio("Content tools platform",["Facebook","Shopify Blog"],horizontal=True)
        show_content_marketing(base,"facebook" if name=="Facebook" else "shopify",dates=(start,end),latest=latest)
