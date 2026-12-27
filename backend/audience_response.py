"""Combined publication response by distribution scope. Never sum viewers."""
from backend.organic_scope import utc, measurement

VIEWERS = "Viewers (Facebook combined)"
FB_COUNT = "Reactions + comments (excluding shares)"
IG_COUNT = "IG all-surface likes + comments (excluding shares and saves)"
FB_RATE = "Combined rate excluding shares (%)"
IG_RATE = "IG all-surface rate excluding shares and saves (%)"
IG_VIEWS = "IG total views (all surfaces)"
LIKES = "IG total likes (all surfaces)"
COMMENTS = "IG total comments (all surfaces)"
CROSS = "Facebook distribution of IG media"
WINDOWS = {"page_total_media_view_unique":1, "page_viewers_week":7, "page_viewers_days_28":28}


def fields(fb):
    if fb:
        return "Combined reactions","Combined comments","Combined views",FB_COUNT,FB_RATE
    return LIKES,COMMENTS,IG_VIEWS,IG_COUNT,IG_RATE


def calculate(row, spans):
    fb = row["Platform"]=="Facebook"
    a,b,v,count,rate = fields(fb)
    if fb:
        row[VIEWERS] = row.get("Combined unique viewers")
    else:
        row["Instagram-only paid views"] = None
        row["Instagram-only combined views"] = None
        row["Instagram-only combined interactions"] = None
        row["Instagram-only combined rate (%)"] = None
    row[count] = row[rate] = None
    row["Response source"] = row["Response denominator"] = row[count+" UTC"] = None
    for k in (a,b,v,"Combined unique viewers" if fb else CROSS):
        if k in spans:
            row[k+" UTC"] = spans[k][1].isoformat()
    if a not in spans or spans[a]!=spans.get(b):
        return
    row["Response source"] = "Graph API"
    row[count] = row[a]+row[b]
    row[count+" UTC"] = spans[a][1].isoformat()
    if spans.get(v)==spans[a] and row[v]>0:
        row["Response denominator"] = row[v]
        row[rate] = 100*row[count]/row[v]


def summary(rows, platform):
    fb = platform=="Facebook"
    a,b,v,count,rate = fields(fb)
    rows = [r for r in rows if r["Platform"]==platform]
    result = {"Platform":platform,"Scope":"Facebook combined" if fb else "All surfaces including possible Facebook delivery",
              "Publications":len(rows)}
    for k in (a,b,count,v,*(() if fb else (CROSS,))):
        values = [r[k] for r in rows if r.get(k) is not None]
        result[k] = sum(values) if values else None
        result[k+" coverage"] = f"{len(values)}/{len(rows)}"
    if not fb:
        result["Instagram-only paid views"] = None
        result["Instagram-only combined rate (%)"] = None
    if fb:
        result["Publication Viewers coverage"] = f"{sum(r.get(VIEWERS) is not None for r in rows)}/{len(rows)}"
    good = [r for r in rows if r.get(rate) is not None]
    result["Response sources"] = ", ".join(sorted({r["Response source"] for r in rows if r.get("Response source")})) or None
    views = sum(r["Response denominator"] for r in good)
    actions = sum(r[count] for r in good)
    result.update({rate:100*actions/views if views else None,"Matched interactions":actions if views else None,
                   "Matched views":views or None,"Rate coverage":f"{len(good)}/{len(rows)}"})
    return result


def page_periods(data, start, end):
    # A rolling value is a point at the end of a Meta reporting day.
    latest = {}
    for r in data.get("page",[]):
        days = WINDOWS.get(r.get("metric"))
        if not days or r.get("basis")!=("day" if days==1 else "point") or r.get("test"):
            continue
        if not (r.get("page_id") and r.get("api_version")=="v26.0" and r.get("availability")=="Reported"
                and measurement(r.get("value")) and utc(r.get("collected_at")) and utc(r.get("period_end_at"))):
            continue
        day = str(r["day"])
        if not str(start)<=day<=str(end):
            continue
        key = (r["page_id"],day,days)
        if key not in latest or utc(r["collected_at"])>utc(latest[key]["collected_at"]):
            latest[key] = r
    return [{"Page":page,"End date (Pacific)":day,"Days":days,"Page Viewers (combined)":r["value"],
             "Exact selection":day==str(end) and days==(end-start).days+1,"Collected UTC":r["collected_at"]}
            for (page,day,days),r in sorted(latest.items()) if days==1 or day==str(end)]


def apply(report, periods, lifetime):
    suite = report["suite"]
    rows = report["rows"]
    platforms = [p for p in ("Facebook","Instagram") if any(r["Platform"]==p for r in rows)]
    if lifetime:
        lookup = {(r["Platform"],r["Platform ID"]):r for r in suite["Distribution"]}
        for row in rows:
            if row["Platform"]!="Facebook" or row.get(FB_COUNT) is not None:
                continue
            raw = lookup.get(("Facebook",row["Platform ID"]),{})
            a,b = "CSV Reactions (unsplit)","CSV Comments (unsplit)"
            stamp = utc(raw.get(a+" UTC"))
            if not stamp or stamp!=utc(raw.get(b+" UTC")) or not all(measurement(raw.get(k)) for k in (a,b)):
                continue
            row[FB_COUNT] = raw[a]+raw[b]
            row[FB_COUNT+" UTC"] = stamp.isoformat()
            row["Response source"] = "Business Suite CSV"
            v = raw.get("CSV unsplit views")
            if measurement(v) and v>0 and utc(raw.get("CSV views as of"))==stamp:
                row["Response denominator"] = v
                row[FB_RATE] = 100*row[FB_COUNT]/v
    suite["Audience response"] = [summary(rows,p) for p in platforms]
    if "Facebook" in platforms:
        suite["Page Viewers"] = periods
    by_id = {(r["Platform"],r["Platform ID"]):r for r in rows}
    if not lifetime:
        by_id = {(r["Platform"],r["Platform ID"]):r for r in report.get("lifetime_rows",[])}
    for table in ("Distribution","Reel performance"):
        for d in suite.get(table,[]):
            row = by_id.get((d["Platform"],d["Platform ID"]))
            if row is None:
                continue
            fb = d["Platform"]=="Facebook"
            keys = (*fields(fb),VIEWERS if fb else CROSS,"Response source","Response denominator",
                    *(name+" UTC" for name in fields(fb)[:4]))
            for k in keys:
                d[k] = row.get(k)
