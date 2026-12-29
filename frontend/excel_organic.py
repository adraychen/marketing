"""Organic Excel tables. Selected metrics, dated snapshots and lifetime readings stay separate."""
from collections import defaultdict
from statistics import mean, median

from backend import organic_observations as obs, audience_response as response, primary
from backend.organic_scope import REPORT_ZONE, utc, MEDIA
from frontend.excel_reports import context, days, pick, present, ranking, safe_url, summary_header, words

SOCIAL = ("Organic Views","Paid Views","Combined Views","All-Surface Views","Facebook distribution of IG media",
          "Reactions","Likes","Comments","Interactions")
BUSINESS = {"Tagged sessions":"Tagged sessions","Engaged sessions":"Engaged sessions","Product views":"Product views",
            "Adds to cart":"Adds to cart","Checkouts":"Checkouts","Verified organic enquiries":"Enquiries",
            "GA4 purchases":"GA4 purchases","Shopify orders":"Shopify orders","Shopify revenue":"Shopify revenue CAD"}
WINDOWS = {"1 hour":1,"6 hours":6,"24 hours":24,"48 hours":48,"72 hours":72,"7 days":168,"14 days":336,"30 days":720}


def identity(r):
    return r.get("Platform"),r.get("Platform ID")


def stats(rows,key,fn=sum):
    values=[r[key] for r in rows if isinstance(r.get(key),(float,int))]
    return fn(values) if values else None


def pct(value):
    return value/100 if value is not None else None


def growth(info,windows,latest,source):
    row=pick(info,"Platform","Publication ID","Collection","Reference","Format","Publication date","Toronto time",
             "Age (days)","Publication URL","Promotion")
    readings=[]
    for label,hours in WINDOWS.items():
        w=windows.get(label,{})
        age=w.get("Actual hours")
        value=w.get("Observed "+MEDIA)
        if (w.get("Status") in ("Exact","Incomplete · observed before boundary") and
                age is not None and hours-1<=age<=hours and value is not None):
            readings.append((age,value))
        else:
            age=value=None
        row[label+" organic views"]=value
        row[label+" actual hours"]=age
    row["Lifetime organic views"]=latest
    row["Lifetime source"]=source
    if latest is not None:
        readings.append((float("inf"),latest))
    revised=any(b[1]<a[1] for a,b in zip(readings,readings[1:]))
    row["Coverage"]="Counter declined" if revised else "Actual ages shown · approximate unless exact" if readings else "Unavailable"
    if not revised and "CSV" not in str(source):
        for a,b in (("24 hours","72 hours"),("72 hours","7 days"),("7 days",None)):
            x=row[a+" organic views"]
            y=row[b+" organic views"] if b else latest
            if x is not None and y is not None and (not b or row[b+" actual hours"]>row[a+" actual hours"]):
                row["Gain "+a+" to "+(b or "latest")]=y-x
        for label in ("24 hours","72 hours"):
            if latest and row[label+" organic views"] is not None:
                row[label+" share of lifetime %"]=row[label+" organic views"]/latest
    return row


def creative(items):
    buckets=defaultdict(list)
    for item in items:
        for field in ("Collection","Reference","Format","Creative theme","Call to action","Platform","Promotion",
                      "Day","Posting window","Duration band"):
            value=item.get(field)
            if present(value):
                buckets[item["Platform"],field,value].append(item)
    output=[]
    for (platform,field,value),rows in buckets.items():
        count=sum(r.get("Organic Views") is not None for r in rows)
        matched=[r for r in rows if r["Engagement rate"] is not None and r["Matched views"] and r["Matched actions"] is not None]
        denominator=stats(matched,"Matched views")
        output.append({"Platform":platform,"Group by":field,"Group":value,"Publications":len(rows),
                       "Measured publications":count,"Coverage":f"{count}/{len(rows)} organic · {len(matched)} rates",
                       "Organic Views":stats(rows,"Organic Views"),"Mean views":stats(rows,"Organic Views",mean),
                       "Median views":stats(rows,"Organic Views",median),"Mean 24h views":stats(rows,"24 hours organic views",mean),
                       "Mean 7d views":stats(rows,"7 days organic views",mean),
                       "Interactions":stats(rows,"Interactions"),
                       "Engagement rate":stats(matched,"Matched actions")/denominator if denominator else None,
                       "Mean watch seconds":stats(rows,"Average watch seconds",mean),
                       "Median skip %":stats(rows,"Skip %",median)})
    return output


def daily(scope,sheets,items,platforms):
    samples=defaultdict(list)
    for r in sheets.get("Lifetime snapshots",[]):
        stamp=utc(r.get("Observed UTC"))
        if stamp:
            samples[identity(r),stamp.astimezone(REPORT_ZONE).date()].append((stamp.isoformat(),
                {k:v for k,v in r.items() if k in (MEDIA,"Paid views","Combined views","Combined reactions","Combined comments",
                 response.LIKES,response.COMMENTS,response.IG_VIEWS) and v is not None}))
    series={str(r["Date"]):r for r in sheets["Daily"] if r.get("Period")=="Current"}
    viewers={str(r["End date (Pacific)"]):r["Page Viewers (combined)"] for r in sheets.get("Page Viewers",[]) if r["Days"]==1}
    result=[]
    for day in days(scope):
        for platform in platforms:
            posts=[r for r in items if r["Platform"]==platform and r["Publication date"]==day]
            reels=sum("reel" in str(r["Format"]).lower() for r in posts)
            observations=[]
            for item in items:
                if item["Platform"]!=platform or platform not in primary.SOCIAL:
                    continue
                points=samples.get(((platform,item["Publication ID"]),day))
                if points:
                    r={"Platform":platform,"Publication date (UTC)":item["Published UTC"]}
                    obs.measure(r,points,day,day)
                    observations.append(r)
            summary=primary.row(response.summary(observations,platform)) if observations else {}
            row={"Date":day,"Day":day.strftime("%A"),"Platform":platform,
                 "Standard posts":len(posts)-reels if posts or platforms[platform] is not None else None,
                 "Reels":reels if posts or platforms[platform] is not None else None,
                 "Organic Views":stats(observations,MEDIA),"Paid Views":stats(observations,"Paid views"),
                 **pick(summary,*SOCIAL[2:]),"Engagement rate":pct(summary.get("Engagement Rate")),
                 "Coverage":f"{len(observations)} observed · {summary.get('Rate coverage','no')} rates",
                 "Page Viewers (Pacific)":viewers.get(str(day)) if platform=="Facebook" else None}
            for k in ("Tagged sessions","Shopify orders","Shopify revenue","Verified organic enquiries"):
                row[BUSINESS[k]]=series.get(str(day),{}).get(platform+" · "+k)
            if platform=="Facebook":
                row["Page organic 3s plays"]=series.get(str(day),{}).get("Organic 3-second video views")
            result.append(row)
    return result


def tables(scope,sheets):
    notes=context(scope)
    index=lambda name:{identity(r):r for r in sheets.get(name,[])}
    ids,distribution,period,lifetime=map(index,("Content identifiers","Distribution","Selected period","Lifetime through end"))
    windows=defaultdict(dict)
    for w in sheets.get("Observation windows",[]):
        windows[identity(w)][w["Window"]]=w
    links=defaultdict(list)
    for link in sheets.get("Enquiries and links",[]):
        if link.get("item_id"):
            links[str(link["item_id"])].append(link)
    items,content,reels,curves,commerce,audience=[],[],[],[],[],[]
    for r in sheets.get("Content",[]):
        key=identity(r)
        platform,pid=key
        d=distribution.get(key,{})
        meta=ids.get(key,{})
        pub=utc(r.get("Publication date (UTC)"))
        local=pub.astimezone(REPORT_ZONE) if pub else None
        caption=meta.get("Full caption") or r.get("Full caption")
        ref=r.get("Citizen reference") or d.get("Reference candidate")
        duration=d.get("Duration (s)")
        avg=d.get("API average (s)")
        destinations=links.get(str(r.get("Content ID")),[])
        link=destinations[0] if len(destinations)==1 else {}
        themes=r.get("Caption themes") or d.get("CTA / themes")
        cta=words([t for t in str(themes or "").split(", ") if t in ("Message CTA","Offer")])
        if not link and caption:
            from re import findall
            product_urls=[safe_url(value.rstrip(".,)")) for value in findall(r"https://(?:www\.)?okoostore\.com/products/[^\s<>]+",caption)]
            if len(set(product_urls))==1:
                link={"url":product_urls[0]}
        core={"Platform":platform,"Publication ID":pid,"Collection":d.get("Collection") or "Unknown",
              "Reference":ref,"Product evidence":"Classification or caption candidate" if ref or d.get("Collection") else None,"Format":r.get("Content type") or d.get("Type"),
              "Publication date":local.date() if local else None,
              "Toronto time":(local.hour*60+local.minute)/1440 if local else None,
              "Day":local.strftime("%A") if local else None,
              "Posting window":("Overnight" if local.hour<6 else "Morning" if local.hour<12 else "Afternoon" if local.hour<17 else "Evening") if local else None,
              "Age (days)":r.get("Age at observation (days)"),"New publication":r.get("Published in period"),
              "Promotion":d.get("Promotion evidence") or "Unknown","Linked spend CAD":d.get("Period spend CAD"),
              "Creative theme":themes,"Creative":d.get("Creative"),"Call to action":cta,
              "Publication URL":safe_url(r.get("URL") or meta.get("URL")),
              "Product URL":safe_url(link.get("url") or r.get("Product URL")),
              "Media URL":safe_url(r.get("Media URL") or d.get("Media URL")),
              "Matching caption ID":r.get("Matching copy on other platform"),"Caption":caption or r.get("Content")}
        life=d if "Organic Views" in d else lifetime.get(key,{})
        core["New publication"]="Yes" if core["New publication"] is True else "No" if core["New publication"] is False else None
        curve=growth(core,windows[key],life.get("Organic Views"),life.get("Organic view source"))
        curve["Lifetime reading UTC"]=life.get("Organic through UTC") or life.get("Views through UTC")
        curves.append(curve)
        values={**pick(r,*SOCIAL),"Engagement rate":pct(r.get("Engagement Rate")),
                "Matched views":r.get("Response denominator"),
                "Matched actions":r.get("Rate numerator",r.get("Interactions")) if r.get("Response denominator") else None,
                "Lifetime Viewers":life.get("Viewers")}
        business={BUSINESS[k]:r.get(k) for k in BUSINESS}
        business["Link clicks"]=r.get("Combined link clicks") if platform=="Facebook" else r.get("Link clicks")
        row={**core,**values,"Period organic views":period.get(key,{}).get("Organic Views"),
             "Lifetime organic views":life.get("Organic Views"),"Views per day":r.get("Views per day"),
             **business,"Coverage":r.get("Data status"),"Limitations":r.get("Response coverage note"),
             **pick(r,"Organic view source","Response source","Response from UTC","Interactions UTC","Rate from UTC",
                    "Rate through UTC","Observed at (UTC)","View reconciliation")}
        content.append(row)
        video={"Duration (s)":duration,"Average watch seconds":avg,"Total watch seconds":d.get("API total (s)"),
               "Average watched %":avg/duration if duration and avg is not None else None,
               "Skip %":pct(d.get("IG native skip rate")),
               **pick(d,"Initial Reel plays","Replays","Video 3s views","Organic video 3s views","Paid video 3s views",
                      "IG profile visits","IG API follows","Reel follows","API average UTC")}
        if "reel" in str(core["Format"]).lower():
            reels.append({**core,**video,**pick(d,*SOCIAL,"Viewers","Response source"),"Engagement rate":pct(d.get("Engagement Rate")),
                          "Lifetime through UTC":d.get("Organic through UTC")})
        items.append({**row,**video,"Published UTC":r.get("Publication date (UTC)"),
                      "Duration band":("Under 15s" if duration<15 else "15–29s" if duration<30 else "30–59s" if duration<60 else "60s+") if duration else None,
                      **pick(curve,"24 hours organic views","7 days organic views")})
        commerce.append({**pick(core,"Platform","Publication ID","Collection","Reference","Product URL"),
                         "Campaign":words(x.get("campaign") for x in destinations),**business,
                         "GA4 purchase rate %":pct(r.get("GA4 purchases / sessions %")),
                         "GA4 coverage":r.get("GA4 import coverage"),"Shopify coverage":r.get("Shopify import coverage")})
        signals=pick(d,"Viewers","Follower views","Non-follower views","IG profile visits","IG API follows","Reel follows")
        if any(present(v) for v in signals.values()):
            audience.append({"Scope":"Publication lifetime","Platform":platform,"Publication ID":pid,**signals})
    for p in sheets["Platforms"]:
        if any(p.get(k) is not None for k in BUSINESS):
            commerce.append({"Platform":p["Platform"],"Publication ID":"Platform total",
                             **{v:p.get(k) for k,v in BUSINESS.items()},
                             "GA4 coverage":p.get("GA4 import coverage"),"Shopify coverage":p.get("Shopify import coverage")})
    for r in sheets.get("Page Viewers",[]):
        audience.append({"Scope":"Page · Pacific","Platform":"Facebook","Viewers":r["Page Viewers (combined)"],
                         **pick(r,"End date (Pacific)","Days","Exact selection")})
    for platform in primary.SOCIAL:
        dates=[r["Observed at (UTC)"] for r in items if r["Platform"]==platform and r.get("Observed at (UTC)")]
        if dates:
            notes[platform+" latest observation utc"]=max(dates)
    summary=summary_header(notes)
    grouped=creative(items)
    platform_rows=[]
    monitored={}
    for p in sheets["Platforms"]:
        name=p["Platform"]
        monitored[name]=p.get("Content published")
        sample=[r for r in items if r["Platform"]==name]
        new=[r for r in sample if r["New publication"]=="Yes"]
        old=[r for r in sample if r["New publication"]=="No"]
        views=next((r for r in sheets.get("Publication views",[]) if r["Platform"]==name),{})
        reactions=next((r for r in sheets.get("Audience response",[]) if r["Platform"]==name),{})
        data={**views,**reactions}
        counts={"Monitored":len(sample),"Published":monitored[name],"Published reels":views.get("Published reels")}
        if counts["Published"] is not None and counts["Published reels"] is not None:
            counts["Standard posts"]=counts["Published"]-counts["Published reels"]
        values={**counts,**pick(data,*SOCIAL),"Engagement rate":pct(data.get("Engagement Rate")),
                "Page Viewers":next((r["Viewers"] for r in audience if r.get("Exact selection") and name=="Facebook"),None),
                **{v:p.get(k) for k,v in BUSINESS.items()}}
        platform_rows.append({"Platform":name,**values,
            "New · organic views":stats(new,"Organic Views"),"Older · organic views":stats(old,"Organic Views"),
            "New · mean organic views":stats(new,"Organic Views",mean),"New · median organic views":stats(new,"Organic Views",median),
            **{k:v for k,v in data.items() if k.endswith(" coverage")},"Lifetime viewer scope":"Distinct per publication only",
            "New · period organic views":stats([period.get((name,v["Publication ID"]),{}) for v in new],"Organic Views"),
            "Older · period organic views":stats([period.get((name,v["Publication ID"]),{}) for v in old],"Organic Views"),
            "Period · organic views":stats([v for key,v in period.items() if key[0]==name],"Organic Views"),
            "Latest organic UTC":views.get("Last reading UTC")})
        if data.get("Organic Views") is None and p.get("Organic Views") is not None:
            platform_rows[-1]["Account organic views"]=p["Organic Views"]
            values["Account organic views"]=p["Organic Views"]
        for metric,value in values.items():
            source={"Published":"Content published",**{v:k for k,v in BUSINESS.items()}}.get(metric)
            before=next((r for r in sheets["Performance summary"] if r.get("Platform")==name and source and r.get("Metric")==source),{})
            if value is not None or before.get("Previous") is not None:
                summary.append({"Section":name,"Metric":metric,"Current period":value,"Previous period":before.get("Previous"),
                    "Change":before.get("Change"),"Change %":before.get("Relative change"),
                    "Coverage":data.get("Rate coverage" if metric=="Engagement rate" else metric+" coverage") or before.get("Daily coverage")})
        def label(r):
            return f"{r['Collection']} · {r['Format']} · {r['Publication ID']}"
        summary.extend(ranking(name+" · top publications",sample,"Organic Views",label))
        summary.extend(ranking(name+" · top reels",[r for r in sample if "reel" in str(r["Format"]).lower()],"Organic Views",label))
        summary.extend(ranking(name+" · audience response",sample,"Interactions",label))
        for field in ("Collection","Format"):
            summary.extend(ranking(name+" · "+field,[g for g in grouped if g["Platform"]==name and g["Group by"]==field and g["Group"]!="Unknown"],
                                   "Organic Views",lambda g:f"{g['Group']} · {g['Publications']} publications"))
        if views.get("Source differences"):
            notes[name+" reconciliation"]=f"Combined and split totals differ for {views['Source differences']} publications. No allocation made."
    notes.update({"Monitored publications":len(items),"Verified organic views (publication count)":sum(r.get("Organic Views") is not None for r in items),
        "Views":"Organic excludes advertising. Facebook Combined includes paid. Instagram All-Surface may include Facebook distribution. Never subtract or add overlapping views. Instagram paid views are unsupported.",
        "Viewers":"Estimated distinct accounts including paid exposure. Never sum. Page values use Pacific days and exact windows.",
        "Interactions":"Matched reactions or likes plus comments including paid activity. Shares and saves excluded. Engagement rate divides matched interactions by compatible positive total views.",
        "Performance basis":"Content and rankings use the selected basis. Period activity is observed change. Lifetime is cumulative at cutoff. Reels use lifetime readings. Spend and business outcomes use selected dates.",
        "Growth":"Last observation within the final hour of each closed window. Compare actual hours. No interpolation. Shares of lifetime use observed values only. Open windows are unavailable.",
        "Daily":"Posts are counted by publication date. Audience activity uses within-day observations only, often partial. Never sum daily viewers. Daily changes may omit overnight activity.",
        "Creative labels":"Collections may come from overrides or inferred captions. References and themes are candidates, not verified product matches. Matching captions do not verify identical media. Unknown promotion is inconclusive.",
        "Video":"Average watched is watch time divided by duration, not completion. Unverified retention interval indices are omitted.",
        "Attribution":"Platform totals overlap individual links. Tagged GA4 sessions differ from clicks. Shopify uses verified tagged orders. Missing tracking is unknown. Do not sum GA4 purchases and Shopify orders.",
        "Audience":"No verified country, Canadian share or demographic breakdown in this publication feed.",
        "Comparisons":"Prior values and changes appear only where supported. Missing comparison does not imply no change."})
    for p in sheets["Platforms"]:
        coverage=words(f"{k} {p[k]}" for k in ("GA4 import coverage","Shopify import coverage") if p.get(k))
        if coverage:
            notes[p["Platform"]+" attribution coverage"]=coverage
    warnings=words(r.get("Warning") for r in sheets.get("Source status",[]))
    if warnings:
        notes["Coverage warnings"]=warnings
    result={"Executive Summary":summary,"Platform Performance":platform_rows,"Content Performance":content,
            "Reel Performance":reels,"Content Growth":curves,"Creative Analysis":grouped,
            "Daily Performance":daily(scope,sheets,items,monitored),"Website & Sales":commerce}
    if audience:
        result["Audience Insights"]=audience
    result["Reporting Context"]=[{"Topic":k,"Explanation":v} for k,v in notes.items()]
    return result
