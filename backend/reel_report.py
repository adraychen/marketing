"""Side-by-side lifetime evidence. No cross-provider arithmetic or imputation."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re
from backend.organic_scope import MEDIA, REACH, REPORT_ZONE, utc
from backend.organic_observations import FB, IG, VIDEO
from backend.reel_fields import AUDIENCE,FB_EXTRA
from backend.organic_engagement import annotate, csv_fields

TERMS = {
    "Views":"Displays or plays, including repeats. Instagram Media Insights views are organic. total_views includes ads and Facebook.",
    "Viewers":"Unique media viewers under the source definition. Never sum people across posts.",
    "Reach":"Accounts reached. Distinct from viewers and impressions.",
    "Organic views":"Explicit non-ad segment only. CSV values are lifetime at export.",
    "Boosted views":"Explicit boosted post segment. Other ad delivery is separate.",
    "Combined views":"Unsplit Facebook views including any paid delivery.",
    "Average watch":"Native source average in seconds. Percentage watched divides by duration and can exceed 100%.",
    "Retention":"Source interval values have separate denominators. No verified seconds axis.",
    "Completion":"Requires direct evidence of full plays with a compatible denominator.",
    "Engagement rate":"Interactions divided by views from matched observations.",
    "Website sessions":"Tagged GA4 visits, distinct from ad clicks.",
    "Verified enquiries":"Logged, verified customer contacts. Messages alone do not qualify."
}


def registry(details, row, available):
    fb = row["Platform"]=="Facebook"
    for key,label in (FB if fb else IG).items():
        state,attempt = details.get("field_status",{}).get(key,(None,None))
        successful = next((stamp for stamp,values in reversed(details["observations"]) if label in values),None)
        video = key in VIDEO
        edge = "/{video-id}/video_insights" if video else "/{post-id}/insights" if fb else "/{media-id}/insights"
        field = key
        if fb and key in ("comments","shares","reactions"):
            edge = "/{post-id}"
            field = key if key=="shares" else key+(".filter(stream)" if key=="comments" else "")+".limit(0).summary(true)"
            if state=="Reported via reactions by type":
                edge, field = "/{post-id}/insights","post_reactions_*_total"
        split = key in ("post_media_view_organic","post_media_view_paid")
        if split or key in AUDIENCE:
            field = "post_media_view"
        if key=="link_clicks":
            field = "post_clicks_by_type"
        alt = available.get(label)
        yield {"Platform":row["Platform"],"Account":details.get("account"),"Platform ID":row["Platform ID"],
               "Type":row["Content type"],"Metric":label if fb or label==MEDIA else label.replace("Organic ","API "),
               "Field":field,"Endpoint":edge,"Version":"v26.0","Period":"Lifetime",
               "Scope":("Organic" if label in (MEDIA,"Organic video 3s views") else "Paid" if label in ("Paid views","Paid video 3s views") else "Combined") if fb else ("Organic" if key in ("views","likes","comments","total_interactions") else "Combined" if key in ("total_views","total_comments","total_likes") else "Unknown"),
               "Breakdown":"is_from_ads" if split else "is_from_followers" if key in AUDIENCE else None,"Unit":"ms" if "(ms)" in label else "source percentage" if key=="reels_skip_rate" else "count",
               "Permission":"pages_read_engagement / read_insights" if fb else "instagram_basic / instagram_manage_insights",
               "Last success":successful,"Last attempt":attempt,"API result":state,"CSV comparator":alt,
               "Status":("Both sources" if alt else "API") if successful else state or "Unverified",
               "Reference":"https://developers.facebook.com/docs/"+("graph-api/reference/insights/" if fb else "instagram-platform/reference/instagram-media/insights/")}


def build(report, details, batches, corrections, f, delivery=None):
    items = {r["Content ID"]:r for r in (report["rows"] if f.latest and f.snapshots else report["lifetime_rows"])
             if r["Platform"] in ("Facebook","Instagram")}
    history, source, retention, comparison, metrics, result = [],[],[],[],[],[]
    by_id = defaultdict(list)
    for b in sorted(batches,key=lambda b:(b["observed"],b["imported"]),reverse=True):
        if f.platform not in ("All Organic","Meta",b["platform"].title()):
            continue
        history.append({"Batch":str(b["batch"]),"Platform":b["platform"],"Account":b["account"],
                        "Collection":"Manual", "Refresh status":"Reversed" if b["reversed"] else
                        "Backup observation" if b["platform"]=="facebook" else
                        "Review for refresh" if datetime.now(timezone.utc)-b["observed"]>timedelta(days=7) else "Within 7 days",
                        "Export":b["preset"],"Lifetime as of":b["observed"],"Source timezone":b["zone"],
                        "Imported":b["imported"],"Reversed":b["reversed"],"Rows":len(b["records"]),
                        "Unmatched":sum(not x["item"] for x in b["records"])})
        for metric in ("Views","Views from Organic posts","Views from Boosted posts"):
            reported=[x["values"][metric] for x in b["records"] if metric in x["values"]]
            history[-1]["File "+metric]=sum(reported) if reported else None
            history[-1][metric+" coverage"]=f"{len(reported)}/{len(b['records'])}"
        if b["reversed"] or (not (f.latest and f.snapshots) and b["observed"].astimezone(REPORT_ZONE).date()>f.end):
            continue
        for x in b["records"]:
            if x["item"] in items:
                by_id[x["item"]].append((b,x))
    for item,r in items.items():
        fb = r["Platform"]=="Facebook"
        info = details[item]
        identity = {k:r.get(k) for k in ("Platform","Platform ID")}
        observed = {}
        for stamp,data in info["observations"]:
            for label,value in data.items():
                observed[label] = (value,stamp)
        mapping = ({"Combined views":"Views","Combined unique viewers":"Viewers",MEDIA:"Views from Organic posts",
                    "Paid views":"Views from Boosted posts",
                    "Combined reactions":"Reactions","Combined comments":"Comments","Combined shares":"Shares",
                    "Combined average watch time (ms)":"Average Seconds viewed","Combined watch time (ms)":"Seconds viewed"}
                   if fb else {"IG total views (all surfaces)":"Views","IG total likes (all surfaces)":"Likes",
                               "IG total comments (all surfaces)":"Comments",REACH:"Reach","Likes / Reactions":"Likes","Comments":"Comments","Shares":"Shares","Saves":"Saves"})
        values, times = {},{}
        for b,x in by_id[item]:
            key = {**identity,"CSV post":x["post"],"Batch":str(b["batch"]),"CSV observed":b["observed"]}
            fields = {}
            for field,v in x["values"].items():
                if " at interval " in field:
                    name,index = field.rsplit(" at interval ",1)
                    retention.append({**key,"Denominator":name,"Interval index":int(index),"Source value":v})
                else:
                    fields[field]=v
                    values.setdefault(field,v)
                    times.setdefault(field,b["observed"])
            source.append({**key,"Source publication":x["published"],"Scope":"Lifetime · unsplit unless specified",**fields})
            for label,field in mapping.items():
                if field not in fields:
                    continue
                a,t = observed.get(label,(None,None))
                if "(ms)" in label and a is not None:
                    a /= 1000
                v=fields[field]
                comparable = fb and a is not None and utc(t)==b["observed"] and field in ("Views","Views from Organic posts","Views from Boosted posts")
                comparison.append({**key,"Metric":field,"API definition":label if label!=REACH else "IG estimated reach","API":a,"API UTC":t,"CSV":v,
                    "Absolute difference":abs(v-a) if comparable else None,
                    "Difference %":100*(v-a)/a if comparable and a else None,
                    "Status":"Missing API" if a is None else "Same value · scope unverified" if not fb and a==v else "Scope unverified" if not fb else
                    "Different timestamps" if utc(t)!=b["observed"] else "Definition unverified" if not comparable else
                    "Conflict" if a!=v else "Matched"})
        retention.extend({**identity,**x} for x in info.get("graphs",[]))
        metrics.extend(registry(info,r,{k:v for k,v in mapping.items() if v in values}))
        avg = "Combined average watch time (ms)" if fb else "API average (ms)"
        total = "Combined watch time (ms)" if fb else "API total (ms)"
        def seconds(k):
            return observed[k][0]/1000 if k in observed else None
        duration = values.get("Duration (sec)") or None
        csv_avg = values.get("Average Seconds viewed")
        three = values.get("3-second video views")
        ads = {(p["Account ID"],p["Ad ID"]):p for p in report["linked"] if p["Platform"]==r["Platform"] and p["Platform ID"]==r["Platform ID"]}
        costs = [a["Paid spend CAD"] for a in ads.values() if a.get("Paid spend CAD") is not None]
        tags = corrections.get(item,{})
        caption = r.get("Full caption") or ""
        product = re.search(r"\b(tsuyosa|skyhawk|promaster(?: dive| land)?|tsuki[- ]yomi|calendrier|attesa|zenshin|series 8|axiom|corso)\b",caption,re.I)
        row = {**identity,"Content":r["Content"],"Type":r["Content type"],"Collection":tags.get("collection") or (product[0].title() if product else "Unknown"),
               "Creative":tags.get("creative") or r["Content type"],"CTA / themes":r.get("Caption themes"),
               "Reference candidate":r.get("Citizen reference"),"Publication UTC":r.get("Publication date (UTC)"),
               "Age (days)":r.get("Age at observation (days)"),"Duration (s)":duration,
               "API combined views":r.get("Combined views") if fb else None,
               "API organic views":r.get(MEDIA),"API paid views":r.get("Paid views"),
               "API viewers":r.get("Combined unique viewers"),"IG API reach":None if fb else r.get(REACH),
               **csv_fields(values,times,fb),
               "CSV organic views":values.get("Views from Organic posts") if fb else None,
               "CSV boosted views":values.get("Views from Boosted posts") if fb else None,
               "CSV boosted as of":times.get("Views from Boosted posts") if fb else None,
               "API paid UTC":r.get("Paid views through UTC") if fb else None,
               "API organic UTC":r.get("Views through UTC"),
               "CSV unsplit views":values.get("Views"),"CSV viewers":values.get("Viewers"),"CSV reach":values.get("Reach"),
               "CSV 3s views":three,"CSV 3s view ratio %":100*three/values["Views"] if fb and three is not None and values.get("Views") and times["Views"]==times["3-second video views"] else None,
               "API average (s)":seconds(avg),"API total (s)":seconds(total),"CSV average (s)":csv_avg,"CSV total (s)":values.get("Seconds viewed"),
               "API watched % (derived)":100*seconds(avg)/duration if duration and avg in observed else None,
               "CSV watched % (derived)":100*csv_avg/duration if duration and csv_avg is not None else None,
               "Completion %":None,"CSV follows":values.get("Follows"),
               "Promotion evidence":"Linked ad in period" if ads else "Boosted lifetime" if fb and values.get("Views from Boosted posts") else "Unknown",
               "Period spend CAD":sum(costs) if costs and len(costs)==len(ads) else None,
               "API views UTC":observed.get("Combined views" if fb else MEDIA,(None,None))[1],
               "All surfaces UTC":observed.get("IG total views (all surfaces)",(None,None))[1],
               "API average UTC":observed.get(avg,(None,None))[1],"CSV views as of":times.get("Views"),
               "CSV organic as of":times.get("Views from Organic posts"),"CSV average as of":times.get("Average Seconds viewed"),
               "Quality":"Separate lifetime readings" if values else "API only",
               **{k:r.get(k) for k in ("URL","Likes / Reactions","Combined reactions","Combined comments","Combined shares","Comments","Shares","Saves","Engagement rate","Tagged sessions","Verified organic enquiries","Shopify orders","Shopify revenue")}}
        days=(delivery or {}).get(row["Platform ID"],[])
        boosts=[day for day,boost in days if boost]
        if days:
            row["First observed delivery"]=min(d for d,_ in days)
            row["Last observed delivery"]=max(d for d,_ in days)
        if boosts:
            row["Promotion evidence"]="Boost delivery at cutoff" if max(boosts)==f.end else "Previously boosted"
        row["Period spend basis"]="Selected dates · exact ad links"
        if fb:
            row.update({name:r.get(name) for name in (*AUDIENCE.values(),*FB_EXTRA.values())})
        if not fb:
            from backend.reel_fields import SUPPLEMENT
            row.update({name:r.get(name) for name in SUPPLEMENT.values()})
        result.append(row)
    groups=defaultdict(list)
    for row in result:
        for field in ("Collection","Creative","CTA / themes","Promotion evidence"):
            groups[row["Platform"],field,row.get(field) or "Unknown"].append(row)
    summary=[]
    from statistics import median
    for (platform,field,name),rows in groups.items():
        entry={"Platform":platform,"Dimension":field,"Group":name,"Sample":len(rows),
               "Caution":"Small sample" if len(rows)<5 else "Check age and delivery before comparing"}
        for key in ("API organic views","API paid views","CSV organic views","CSV boosted views",
                    "API combined views","API watched % (derived)","CSV watched % (derived)","CSV 3s view ratio %","Period spend CAD"):
            readings=[r[key] for r in rows if r.get(key) is not None]
            entry["Median "+key]=median(readings) if readings else None
            entry[key+" n"]=len(readings)
        summary.append(entry)
    for row in result:
        row["Source basis"]="Lifetime through observation · outcomes in selected period"
    return {"Creative comparisons":summary,"Distribution":result,"Reel performance":[r for r in result if "reel" in r["Type"].lower()],
            "Business Suite lifetime":source,"Retention intervals":retention,"CSV batches":history,
            "Source reconciliation":comparison,"API metric registry":metrics,
            "Definitions":[{"Metric":k,"Definition":v} for k,v in TERMS.items()]}

def select_views(report, f):
    """Choose one lifetime reading per publication. Never put CSV in period deltas."""
    from backend.organic_observations import summaries, groups
    lookup = {(r["Platform"],r["Platform ID"]):r for r in report["suite"]["Distribution"]}
    selected = report["rows"]
    latest = f.snapshots and f.latest
    base = selected if latest else report["lifetime_rows"]
    basis = "Latest available" if latest else "Lifetime"
    coverage = {(m["Platform"],m["Platform ID"]):m for m in report["coverage"]
                if m["Basis"]==basis and m["Metric"]==MEDIA}
    for r in base:
        key = (r["Platform"],r["Platform ID"])
        if key not in lookup:
            continue
        source = lookup[key]
        if r.get(MEDIA) is not None:
            r["Organic view source"] = "Graph API"
        elif key[0]=="Facebook" and source["CSV organic views"] is not None:
            stamp = utc(source["CSV organic as of"]).isoformat()
            r.update({MEDIA:source["CSV organic views"],"Organic view source":"Business Suite CSV",
                      "Views through UTC":stamp,"Views from UTC":r.get("Publication date (UTC)"),
                      "Visibility definition":"Lifetime organic views at CSV export. Combined views are independent.",
                      "Data status":"Lifetime · separate observations"})
            if key in coverage:
                coverage[key].update({"Value":r[MEDIA],"Through UTC":stamp,"Coverage":"Business Suite lifetime export","Observations":1})
        source["Selected organic views"] = r.get(MEDIA)
        source["Organic view source"] = r.get("Organic view source")
        source["Organic through UTC"] = r.get("Views through UTC")
        if key[0]=="Facebook":
            if r.get("Paid views") is not None:
                r["Paid view source"]="Graph API"
            elif source.get("CSV boosted views") is not None:
                stamp = utc(source["CSV boosted as of"]).isoformat()
                r.update({"Paid views":source["CSV boosted views"],"Paid view source":"Business Suite CSV",
                          "Paid views through UTC":stamp,"Paid views from UTC":r.get("Publication date (UTC)")})
            source["Selected paid views"] = r.get("Paid views")
            source["Paid view source"] = r.get("Paid view source")
            source["Paid views through UTC"] = r.get("Paid views through UTC")
            check = view_check(r)
            source["View reconciliation"] = r["View reconciliation"] = check
    for m in report["coverage"]:
        if m["Basis"]==basis and m["Metric"]=="Paid views":
            d=lookup.get((m["Platform"],m["Platform ID"]),{})
            if d.get("Paid view source")=="Business Suite CSV":
                m.update({"Value":d["Selected paid views"],"Through UTC":d["Paid views through UTC"],
                          "Coverage":"Business Suite lifetime export","Observations":1})
    for r in selected:
        if r["Platform"]=="Facebook" and not f.snapshots:
            r["View reconciliation"]=view_check(r)
            if r.get(MEDIA) is not None:
                r["Organic view source"]="Graph API"
    for r in base:
        source=lookup.get((r["Platform"],r["Platform ID"]))
        if not source:
            continue
        r = dict(r)
        annotate(r)
        for field in ("Organic interactions","Interaction source","Interactions through UTC","Engagement rate",
                      "Calculated organic rate by views (%)","Calculated organic rate by reach (%)",REACH):
            source[field] = r.get(field)
        for field in ("Shares","Saves"):
            if field in source:
                source["IG API "+field+" (scope unknown)"] = source.pop(field)
    # JSON encoding makes separate copies of the same publication in each table.
    report["suite"]["Reel performance"] = [lookup[(r["Platform"],r["Platform ID"])]
                                            for r in report["suite"]["Reel performance"]]
    report["observed_summary"] = summaries(report["period"],report["lifetime_rows"],report["old"])
    if latest:
        report["observed_summary"].extend({"Basis":"Latest lifetime",**g} for g in groups(selected,"Platform"))
    summary = []
    for platform in report["platforms"]:
        name = platform["Platform"]
        if name not in ("Facebook","Instagram"):
            continue
        rows = [r for r in selected if r["Platform"]==name]
        fb = name=="Facebook"
        other = "Combined views" if fb else "IG total views (all surfaces)"
        valid = [r for r in rows if r.get(MEDIA) is not None]
        times = [utc(r["Views through UTC"]) for r in valid if r.get("Views through UTC")]
        sources = sorted({r.get("Organic view source","Graph API") for r in valid})
        if f.snapshots:
            platform["Post media views coverage"] = f"{len(valid)}/{len(rows)} posts"
        other_times = []
        for r in rows:
            if r.get(other) is not None:
                t = utc(r.get("Combined Views through UTC") if fb else
                        lookup.get((name,r["Platform ID"]),{}).get("All surfaces UTC"))
                if t:
                    other_times.append(t)
        entry = {"Platform":name,"Published":platform.get("Content published"),
                 "Published reels":sum(1 for r in rows if r.get("Published in period") and "reel" in r["Content type"].lower())
                     if platform.get("Content published") is not None else None,
                 "Cohort":len(rows),"Basis":("Latest lifetime" if latest else "Lifetime through cutoff") if f.snapshots else "Observed changes only",
                 "Organic source":" + ".join(sources) or None,
                 "First reading UTC":min(times).isoformat() if times else None,
                 "Last reading UTC":max(times).isoformat() if times else None}
        entry["Combined or all-surface API UTC"] = max(other_times).isoformat() if other_times else None
        fields = [(MEDIA,"Organic views"),(other,other)]
        if fb:
            fields.append(("Paid views","Paid views"))
            entry["Paid source"]=" + ".join(sorted({r["Paid view source"] for r in rows if r.get("Paid view source")})) or None
            entry["Last paid UTC"]=max((r["Paid views through UTC"] for r in rows if r.get("Paid views through UTC")),default=None)
            entry["Source differences"]=sum(r.get("View reconciliation")=="Reported totals differ" for r in rows)
        for metric,label in fields:
            values = [r[metric] for r in rows if r.get(metric) is not None]
            entry[label] = sum(values) if values else None
            entry[label+" coverage"] = f"{len(values)}/{len(rows)}"
        summary.append(entry)
    report["suite"]["Publication views"] = summary


def view_check(row):
    if any(row.get(k) is None for k in (MEDIA,"Paid views","Combined views")):
        return "Incomplete"
    for endpoint in ("from UTC","through UTC"):
        stamps=[row.get(k+endpoint) for k in ("Views ","Paid views ","Combined Views ")]
        if not stamps[0] or len(set(stamps))!=1:
            return "Separate observations"
    return "Matched" if row[MEDIA]+row["Paid views"]==row["Combined views"] else "Reported totals differ"


def qualify(report):
    """Reach is estimated. Keep its scope separate from organic views."""
    for group in ("rows","period","old","lifetime_rows","timeline","checkpoints","coverage",
                  "observed_summary","products","formats","themes","linked","platforms","previous"):
        for r in report.get(group,[]):
            if r.get("Platform")!="Instagram":
                continue
            for key in list(r):
                target = key.replace(REACH,"IG reach (scope unknown)")
                if key in ("Shares","Saves"):
                    target = "IG API "+key+" (scope unknown)"

                if target!=key:
                    r[target]=r.pop(key)
            if r.get("Metric")==REACH:
                r["Metric"]="IG reach (scope unknown)"
            if r.get("Metric") in ("Shares","Saves"):
                r["Metric"]="IG API "+r["Metric"]+" (scope unknown)"
            if "Performance scope" in r:
                r["Engagement rate definition"]="Organic interactions / organic API views from matched observations."
                r["Performance scope"]="Instagram organic views · separate all-surface totals"
                r["Visibility definition"]="Media Insights views exclude ad interactions. CSV and all-surface metrics are separate."

def evidence_table(rows):
    """Source labels and figures are application data, independent of model prose."""
    columns={"API organic":"API organic views","FB API combined":"API combined views",
             "IG all surfaces":"IG total views (all surfaces)","CSV organic":"CSV organic views",
             "CSV boosted":"CSV boosted views","API avg (s)":"API average (s)",
             "CSV avg (s)":"CSV average (s)","IG skip (%)":"IG native skip rate","FB replays":"Replays"}
    table=["**Lifetime evidence by source** · View columns overlap. IG all surfaces can include Facebook and ads.",
           "|Reel|Platform|"+"|".join(columns)+"|","|---|---|"+"---:|"*len(columns)]
    for n,row in enumerate(rows,1):
        vals=[str(row[key]) if row.get(key) is not None else "N/A" for key in columns.values()]
        table.append(f"|{n}|{row['Platform']}|"+"|".join(vals)+"|")
    return table[0]+"\n\n"+"\n".join(table[1:])
