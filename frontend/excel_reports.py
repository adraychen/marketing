"""Presentation-only projections of the existing report. No fetches or state changes."""
from datetime import date, datetime, timedelta
from io import BytesIO
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import re

import xlsxwriter
from backend.organic_scope import REPORT_ZONE


def present(v):
    return v is not None and v not in ("", "N/A", "—", [], {})


def pick(row, *keys):
    return {k:row.get(k) for k in keys}


def words(values):
    if isinstance(values, str):
        return values
    return ", ".join(dict.fromkeys(str(x) for x in values or [] if present(x) and not isinstance(x,(dict,list)))) or None


def safe_url(value):
    if not isinstance(value,str) or len(value)>2000 or re.search(r"[\s\\\x00-\x1f]",value):
        return
    try:
        u=urlsplit(value)
        if u.scheme!="https" or not u.hostname or u.username or u.password:
            return
        params=[(k,v) for k,v in parse_qsl(u.query) if k in
                ("utm_source","utm_medium","utm_campaign","utm_content","utm_term","variant","id","story_fbid","v")]
        return urlunsplit((u.scheme,u.netloc,u.path,urlencode(params),""))
    except ValueError:
        return


def days(scope):
    start,end=(date.fromisoformat(str(scope[k])) for k in ("start","end"))
    for n in range((end-start).days+1):
        yield start+timedelta(days=n)


def context(scope):
    result={"Generated in Toronto":datetime.now(REPORT_ZONE).strftime("%Y-%m-%d %H:%M %Z"),
            "Reporting timezone":"America/Toronto", "Currency":"CAD",
            "Selected period":f"{scope['start']} – {scope['end']}",
            "Previous period":f"{scope['previous_start']} – {scope['previous_end']}" if scope.get("previous_start") else "No comparison",
            "Missing values":"N/A means unavailable or incompatible. Zero is a reported value. Changes require comparable coverage."}
    for k,v in scope.items():
        if k in ("version","data_version","timezone","currency","start","end","previous_start","previous_end","content","Distribution columns"):
            continue
        if k=="selected_dates" and isinstance(v,dict):
            v=f"{v.get('start') or 'Lifetime'} – {v.get('end')}"
        if isinstance(v,list):
            v=words(v)
        if present(v) and not isinstance(v,dict):
            result[k.replace("_"," ").capitalize()]=v
    if "delivery_through" not in scope and "synced_at" in scope:
        result["Delivery through"]="See account coverage below"
    if scope.get("content"):
        result["Publication filter"]=f"{len(scope['content'])} selected"
    return result


def summary_header(notes):
    return [{"Section":"Scope","Metric":key,"Current period":v} for key,v in notes.items()
            if key not in ("Missing values","Generated in Toronto","Currency","Sources","Synced at","Delivery rate basis")]


def ranking(title,rows,key,label,lowest=False):
    valid=[r for r in rows if isinstance(r.get(key),(float,int))]
    return [{"Section":title,"Rank":i,"Item":label(r),"Metric":key,"Current period":r[key],
             "Coverage":r.get("Coverage")} for i,r in enumerate(sorted(valid,key=lambda x:x[key],reverse=not lowest)[:5],1)]


def render(tables):
    output=BytesIO()
    with xlsxwriter.Workbook(output,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False}) as wb:
        wb.set_properties({"title":"Okoo Marketing | Performance review"})
        header=wb.add_format(dict(bold=True,font_color="white",bg_color="#164360",text_wrap=True,valign="vcenter"))
        formats={}
        codes={"money":'"C$"#,##0.00',"percent":"0.00%","ratio":'0.00"×"',
               "date":"yyyy-mm-dd","time":"hh:mm","number":"#,##0.00","integer":"#,##0"}
        def style(kind,band):
            if (kind,band) not in formats:
                cfg=dict(font_name="Calibri",font_size=11,valign="top",font_color="#18364A",
                         bg_color="#EFF6F7" if band else "#FFFFFF")
                if kind in codes:
                    cfg["num_format"]=codes[kind]
                if kind=="link":
                    cfg.update(font_color="#106E73",underline=1)
                if kind=="missing":
                    cfg.update(font_color="#748592")
                if kind in ("text","warning"):
                    cfg.update(text_wrap=True)
                if kind=="warning":
                    cfg.update(bg_color="#FFF1D8",font_color="#754800")
                formats[kind,band]=wb.add_format(cfg)
            return formats[kind,band]

        for index,(name,records) in enumerate(tables.items()):
            sheet=wb.add_worksheet(name)
            sheet.hide_gridlines(2)
            sheet.set_tab_color("#164360" if not index else "#17857E")
            rows=records or [{"Coverage":"No supported observations in this selection."}]
            keys=list(dict.fromkeys(k for r in rows for k in r))
            keys=[k for k in keys if any(present(r.get(k)) for r in rows)]
            if not keys:
                rows,keys=[{"Coverage":"No verified measurements"}],["Coverage"]
            widths=[]
            for j,k in enumerate(keys):
                width=64 if k in ("Caption","Primary text","Explanation") else 38 if k in (
                    "Campaign","Ad set","Ad","Item","Coverage","Metric","Description","Headline","Placement settings",
                    "Targeting","Current period","Section","Limitations") else min(30,max(17,len(k)+3,23 if "ID" in k else 0))
                widths.append(width)
                sheet.set_column(j,j,width)
                sheet.write_string(0,j,k,header)
            sheet.set_row(0,36)
            sheet.freeze_panes(1,min(2,len(keys)-1))
            sheet.autofilter(0,0,len(rows),len(keys)-1)
            for i,r in enumerate(rows,1):
                height=21
                for j,k in enumerate(keys):
                    v=r.get(k)
                    metric=(r.get("Metric") if k in ("Current period","Previous period","Change") else k) or k
                    if not present(v):
                        sheet.write_string(i,j,"N/A",style("missing",i%2))
                        continue
                    if k.endswith(" ID") or k=="Account":
                        v=str(v)
                    if isinstance(v,str) and re.fullmatch(r"\d{4}-\d\d-\d\d",v) and k.endswith(("date","Date","Start","End")):
                        v=date.fromisoformat(v)
                    if isinstance(v,date):
                        sheet.write_datetime(i,j,v,style("date",i%2))
                    elif isinstance(v,(int,float)) and not isinstance(v,bool):
                        kind="integer" if float(v).is_integer() else "number"
                        if "CAD" in metric and not metric.endswith("%"):
                            kind="money"
                        elif "%" in metric or metric.endswith("CTR") or metric=="Engagement rate":
                            kind="percent"
                        elif "ROAS" in metric:
                            kind="ratio"
                        elif k=="Toronto time":
                            kind="time"
                        sheet.write_number(i,j,v,style(kind,i%2))
                    else:
                        val=str(v)
                        link=safe_url(val) if k.endswith("URL") else None
                        if link:
                            sheet.write_url(i,j,link,style("link",i%2),link)
                        else:
                            flag=k in ("Coverage","Limitations","Explanation") and re.search("partial|pending|differ|incomplete|failed|declin",val,re.I)
                            sheet.write_string(i,j,val,style("warning" if flag else "text",i%2))
                            lines=sum(1+len(line)//max(1,widths[j]-4) for line in val.splitlines())
                            height=max(height,min(180,15*lines+4))
                sheet.set_row(i,height)
    return output.getvalue()


def workbook(prefix,scope,sheets):
    if prefix=="organic":
        from frontend.excel_organic import tables
    else:
        from frontend.excel_meta import tables
    return render(tables(scope,sheets))
