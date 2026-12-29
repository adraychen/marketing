"""Shared reporting controls and lossless, scope-bound exports."""
import csv
import io
import json
import zipfile
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import xlsxwriter


DELIVERY_FORMATS = True


def clean(value):
    if value is None or isinstance(value, str) and value in ("", "—"):
        return "N/A"
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(value, default=str, ensure_ascii=False)
    if isinstance(value, date):
        return value.isoformat()
    return value


class _ExcelReport(dict):
    """Carry report identity without adding internal fields to either download."""
    def __init__(self, prefix, scope, sheets):
        super().__init__(sheets)
        self.prefix, self.scope = prefix, scope


def package(sheets, zipped=False):
    if not zipped and isinstance(sheets, _ExcelReport):
        from frontend.excel_reports import workbook
        return workbook(sheets.prefix, sheets.scope, sheets)
    buf = io.BytesIO()
    if zipped:
        writer = zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED)
    else:
        writer = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
        title = writer.add_format({"bold": True, "font_color": "white", "bg_color": "#164360", "valign":"vcenter"})
        money = writer.add_format({"num_format":"#,##0.00"})
        percent = writer.add_format({"num_format":"0.00%"})
        points = writer.add_format({"num_format":'0.00"%"'})
    with writer:
        for name, rows in sheets.items():
            rows = rows or [{"Availability":"N/A"}]
            keys = list(dict.fromkeys(k for r in rows for k in r))
            if zipped:
                output = io.StringIO(newline="")
                csv_writer = csv.writer(output)
            else:
                sheet = writer.add_worksheet(name)
                sheet.freeze_panes(1, 1)
                sheet.autofilter(0, 0, len(rows), len(keys)-1)
                sheet.set_row(0, 26)
                for j,k in enumerate(keys):
                    sheet.set_column(j,j,min(56,max(18,len(k)+5,*(len(str(r.get(k,""))) for r in rows[:15]))))
            for i,row in enumerate([dict(zip(keys,keys)), *rows]):
                values = [clean(row.get(k)) for k in keys]
                if zipped:
                    csv_writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v for v in values])
                else:
                    for j,v in enumerate(values):
                        cash = keys[j].lower() in ("sales","spend","shopify revenue","website_purchase_value")
                        key = keys[j]
                        metric = row.get("Metric") if key in ("Current","Previous") else key
                        style = money if cash else None
                        if metric in ("ctr","link_ctr","ctr_previous","link_ctr_previous","All-click CTR","Link CTR"):
                            style = percent
                        elif metric in ("cpc","link_cpc","cpm","cpc_previous","link_cpc_previous","cpm_previous",
                                        "Cost per all click","Cost per link click","CPM"):
                            style = money
                        elif metric=="Engagement Rate" and ("Platform" in row or "Rate coverage" in row):
                            style = points
                        sheet.write(i,j,v,title if not i else style)
            if zipped:
                writer.writestr(name+".csv",output.getvalue().encode("utf-8-sig"))
    return buf.getvalue()


def control(prefix):
    return st.container()


def download(slot,prefix,scope,sheets,ai):
    with slot:
        _download(prefix,scope,sheets,ai)


@st.fragment
def _download(prefix,scope,sheets,ai):
    left,right=st.columns([1,2])
    zipped=left.radio("Report format",["Excel","CSV ZIP"],horizontal=True,key=prefix+":format")=="CSV ZIP"
    with right:
        book = {"Report scope":[{"Filter":k,"Value":v} for k,v in scope.items()], **sheets,
                "AI analysis":[{"Objective":a,"Comparison":b,"Analysis":c["summary"],"Model":c["model"],"Aliases":c["labels"]}
                               for a,b,c in ai]}
        if not zipped and prefix in ("organic","meta-ads"):
            book = _ExcelReport(prefix,scope,sheets)
        ext = "zip" if zipped else "xlsx"
        st.download_button("Download Full Report",package(book,zipped),file_name=f"{prefix}-{scope['end']}.{ext}",
                              mime="application/zip" if zipped else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              on_click="ignore", key=prefix+":report:"+ext)
        st.caption("Ready · CSV ZIP archive" if zipped else "Ready · Excel workbook")


def trends(values,start,end,lifetime,prefix,basis,placements=None):
    st.subheader("Daily performance trends")
    st.caption(basis+" · Gaps indicate unavailable observations.")
    current = pd.date_range(start,end).strftime("%Y-%m-%d").tolist()
    earlier = [] if lifetime else [str(date.fromisoformat(d)-timedelta(days=len(current))) for d in current]
    metrics = [k for k,v in values.items() if any(v.get(d) is not None for d in current+earlier)]
    if metrics:
        metric = st.selectbox("Daily metric",metrics,key=prefix+":daily-field")
        compare = earlier and st.checkbox("Compare previous period", True,key=prefix+":compare")
        fig = go.Figure()
        def trace(label, series, dates, dash="solid"):
            fig.add_scatter(x=current,y=[series.get(d) for d in dates],customdata=dates,name=label,
                            line_dash=dash,mode="lines+markers",connectgaps=False,
                            hovertemplate="%{customdata} · %{y}<extra>%{fullData.name}</extra>")
        trace("Current",values[metric],current)
        if compare:
            trace("Previous",values[metric],earlier,"dash")
        for name,series in (placements or {}).get(metric,{}).items():
            if any(v is not None for v in series.values()):
                trace(name,series,current)
        fig.update_layout(height=340,margin=dict(l=10,r=10,t=20,b=10),legend_orientation="h",
                          hovermode="x unified",yaxis_title=metric)
        st.plotly_chart(fig,key=prefix+":trend")
    else:
        st.info("No daily observations for this selection.")
    return [{"Date":d,"Period":"Current" if d >= str(start) else "Previous",
             **{k:v.get(d) for k,v in values.items()}} for d in current+earlier]


def cached(base,version):
    return [(level,objective,result) for (org,key,objective,level),result in st.session_state.get("meta-analysis-cache",{}).items()
            if (org,key)==(base,version)]


def boosts(rows):
    with st.expander("Boost comparison · original posts and paid delivery"):
        st.caption("Post lifetime values repeat for linked ads. Delivery spend is already included in paid totals. "
                   "A post association alone does not establish a boost. Reach is never added across audiences.")
        if rows:
            st.dataframe(pd.DataFrame(rows).fillna("N/A"),hide_index=True)
        else:
            st.caption("No verified match available in this scope.")
