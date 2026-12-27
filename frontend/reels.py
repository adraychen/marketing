"""Organic report extension. The same filtered records feed the workbook."""
import streamlit as st

from backend.suite import CREATIVES, ZONES
from frontend import views
from backend import primary
PRIMARY_CLEANUP=True
from frontend.client import call, APIError


def manage(route, sheets):
    def send(action, **payload):
        try:
            return call(route+"/suite/"+action,"POST",payload=payload,timeout=45)
        except APIError as exc:
            st.warning(str(exc))
    with st.expander("Optional historical Business Suite CSV · import or reverse lifetime observations"):
        st.caption("Optional. Choose the original export time and publication timezone. A creation-date filter does not date the lifetime counters. Unmatched rows stay in the batch only.")
        st.caption("Batch totals include unmatched rows. Never add overlapping exports. The two initial December observations use download timestamps as proxies for export time.")
        views.table(sheets["CSV batches"],widget_key="suite:batches")
        upload=st.file_uploader("Facebook or Instagram lifetime post CSV",type="csv")
        if upload:
            zone=st.selectbox("Publication timezone",ZONES)
            observed=st.text_input("Export timestamp with UTC offset",placeholder="2026-12-25T22:08:01-05:00")
            try:
                text=upload.getvalue().decode("utf-8-sig")
            except UnicodeError:
                st.error("Choose a UTF-8 export.")
                return
            if observed:
                args=dict(text=text,observed=observed,zone=zone)
                preview=send("preview",**args)
                if preview:
                    rows=preview.pop("rows")
                    st.write(preview)
                    views.table([{"ID":r["post"],"Match":"Matched" if r["item"] else "Unmatched",
                                  "Published":r["published"],**r["values"]} for r in rows],widget_key="suite:preview")
                    baseline={r["Platform ID"].split("_")[-1]:r for r in sheets["Distribution"]
                              if r["Platform"].lower()==preview["platform"]}
                    comparisons=[]
                    for r in rows:
                        match=baseline.get(r["post"])
                        if match:
                            column="API combined views" if preview["platform"]=="facebook" else "API organic views"
                            comparisons.append({"ID":r["post"],column:match[column],"API time":match["API views UTC"],
                                                "CSV views":r["values"].get("Views"),"CSV time":observed,
                                                "Comparison":"Check dates and scope" if match[column]!=r["values"].get("Views") else "Same reading"})
                    if comparisons:
                        views.table(comparisons,widget_key="suite:preview-diff")
                    st.caption("Source values are preserved separately. Check the reconciliation table for differences.")
                    if st.button("Validate and import"):
                        response=send("import",**args)
                        if response:
                            st.session_state["suite-result"]=response["status"]
                            st.rerun()
        if sheets["CSV batches"]:
            batch=st.selectbox("Import batch",sheets["CSV batches"],format_func=lambda b:b["Platform"]+" · "+b["Batch"])
            action="restore" if batch["Reversed"] else "reverse"
            if st.button(action.title()+" selected batch") and send(action,batch=batch["Batch"]):
                st.rerun()


FACEBOOK_VIEW_SPLIT = True


def show(report, route, can_edit):
    sheets=report["suite"]
    if "suite-result" in st.session_state:
        st.success(st.session_state.pop("suite-result"))
    st.subheader("Reel performance")
    st.caption("Lifetime readings at the social cutoff. Spend, tagged sessions, enquiries and orders use the selected dates. Publication filters select the cohort. Changed counters appear in Selected period.")
    rows=sheets["Reel performance"]
    if rows:
        for platform in dict.fromkeys(r["Platform"] for r in rows):
            cohort=[r for r in rows if r["Platform"]==platform]
            fields=["Organic Views"]
            cohort=primary.rows(cohort)
            if platform=="Facebook":
                fields.extend(["Paid Views","Combined Views"])
            else:
                fields.append("All-Surface Views")
            cols=st.columns(len(fields)+1)
            cols[0].metric(platform+" Reels in cohort",len(cohort),border=True)
            for col,key in zip(cols[1:],fields):
                counts=[r[key] for r in cohort if r.get(key) is not None]
                value=f"{sum(counts):,.0f}" if counts else "N/A"
                coverage=f"{len(counts)} of {len(cohort)} {platform} Reels"
                col.metric(key,value,border=True,help=coverage)
                col.caption(coverage)
        views.table(primary.rows(rows),widget_key="suite:reels")
        with st.expander("Individual Reel and audience retention"):
            chosen=st.selectbox("Reel",rows,format_func=lambda r:r["Platform"]+" · "+r["Content"]+" · "+r["Platform ID"])
            def same(r):
                return r["Platform"]==chosen["Platform"] and r["Platform ID"]==chosen["Platform ID"]
            original=next(r for r in report["rows"] if same(r))
            st.text(original["Full caption"])
            st.text(chosen["URL"] or "N/A")
            import pandas as pd
            data=[r for r in report["timeline"] if same(r)]
            if data:
                frame=pd.DataFrame(data).set_index("Observed UTC")
                fields=[k for k in ("Combined views","Organic media views","Paid views") if k in frame]
                if fields:
                    st.caption("Cumulative views at observed times. This chart measures distribution, not retention.")
                    st.line_chart(frame[fields])
            views.table([{"Measurement":k,"Value":str(v) if v is not None else "N/A"} for k,v in primary.row(chosen).items()],widget_key="suite:detail")
            for name,data in (("Cumulative observations",report["timeline"]),("Age windows",report["checkpoints"]),
                              ("Paid delivery",report["linked"]),("Audience and watch time",sheets["Business Suite lifetime"]),
                              ("Retention",sheets["Retention intervals"])):
                st.write(name)
                if name=="Retention":
                    st.caption("Raw source intervals by denominator. The time axis is unverified. No completion or timed drop-off inferred.")
                views.table([r for r in data if same(r)],widget_key="suite:"+name)
    else:
        st.caption("No matching Reels.")
    with st.expander("Distribution, products and creative formats"):
        options=["All","Organic","Combined"]
        if any(r["Platform"]=="Facebook" for r in sheets["Distribution"]):
            options.append("Paid")
        scope=st.radio("Distribution columns",options,horizontal=True)
        keep={"Organic":["Selected organic views","Organic view source","Organic through UTC","API organic views"],
              "Paid":["Selected paid views","Paid view source","Paid views through UTC","API paid views","Period spend CAD"],
              "Combined":["API combined views","IG total views (all surfaces)","All surfaces UTC"]}
        data=sheets["Distribution"]
        if scope!="All":
            data=[{k:r.get(k) for k in ["Platform","Platform ID","Content","Collection","Creative","Promotion evidence",*keep[scope]]} for r in data]
        report["scope"]["Distribution columns"]=scope
        sheets["Distribution selection"]=data
        views.table(primary.rows(data),widget_key="suite:distribution")
        st.caption("Lifetime medians by platform. Check age and sample size before choosing a creative.")
        views.table(primary.rows(sheets["Creative comparisons"]),widget_key="suite:groups")
        if can_edit and sheets["Distribution"]:
            source=st.selectbox("Correct classification",sheets["Distribution"],format_func=lambda r:r["Platform"]+" · "+r["Content"])
            item=next(r for r in report["rows"] if r["Platform ID"]==source["Platform ID"] and r["Platform"]==source["Platform"])
            collection=st.text_input("Collection override · blank restores automatic",key="collection:"+item["Content ID"])
            creative=st.selectbox("Creative override",["",*CREATIVES],key="creative:"+item["Content ID"])
            if st.button("Save classification"):
                try:
                    call(route+"/suite/label","POST",payload=dict(item=item["Content ID"],collection=collection,creative=creative))
                    st.rerun()
                except APIError as exc:
                    st.warning(str(exc))
    with st.expander("API availability, definitions and source reconciliation"):
        for key in ("Definitions","API metric registry","Source reconciliation","Business Suite lifetime"):
            st.write(key)
            views.table(sheets[key],widget_key="suite:"+key)
    if can_edit:
        manage(route,sheets)
