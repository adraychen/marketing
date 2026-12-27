"""Read-only helpers for stored performance. No customer identifiers."""
from collections import defaultdict
from backend import organic_observations as obs
from datetime import date
from fastapi.encoders import jsonable_encoder

from backend.repositories import database
from backend.organic_scope import projected_details, organic_page, local_day
from backend import content_repository, facebook_analytics, commerce


def history(org, first, end, latest=False):
    from backend.suite import view_alias
    from backend.overview_samples import extra_samples
    with database() as cur:
        cur.execute("""select id,source,source_account,external_id,data,published_at from marketing_content_items
                      where organization_id=%s and source in ('facebook','instagram','shopify')
                      and (published_at is null or (published_at at time zone 'America/Toronto')::date<=%s)""",(org,end))
        items = cur.fetchall()
        cur.execute("""select item_id,report,source_account,day,segment,timezone,currency,metrics
                       from marketing_content_daily_metrics where organization_id=%s and day between %s and %s
                       order by day,report,segment""",(org,first,end))
        daily = defaultdict(list)
        for r in cur.fetchall():
            daily[r["item_id"]].append(r)
        cur.execute("""select item_id,observed_at,api_version,metrics from marketing_content_metric_snapshots
                       where organization_id=%s order by observed_at desc""",(org,))
        observations = defaultdict(list)
        for r in cur.fetchall():
            observations[r["item_id"]].append(r)
    details = {}
    for item in items:
        k = item["id"]
        metadata = {field:item["data"].get(field) for field in ("message","caption","content_type","video_id","media_reference")}
        history=[r for r in observations[k] if not item["published_at"] or r["observed_at"]>=item["published_at"]]
        parent = view_alias(item["external_id"]) if item["source"]=="facebook" else None
        if parent:
            # Never calculate a delta between a photo substory and its parent publication.
            for snapshot in history:
                metrics = snapshot["metrics"]
                if metrics.get("view_post_id") != parent:
                    for field in ("post_media_view","post_media_view_organic","post_media_view_paid","ad_segments"):
                        metrics.pop(field,None)
        details[str(k)] = projected_details(dict(source=item["source"],daily=daily[k],metadata=metadata,history=history,
                                                snapshots=[],links=[]),end)
        details[str(k)]["account"]=item["source_account"]
        details[str(k)]["observations"] = obs.observations(item["source"], history, date.max if latest else end)
        # Include only reviewed statuses, never raw Graph diagnostics or response bodies.
        statuses={}
        graphs={}
        details[str(k)]["graphs"]=[]
        if item["source"]=="facebook":
            for sample in history:
                raw=sample.get("metrics") or {}
                if (sample.get("api_version")!="v26.0" or raw.get("test") or raw.get("period")!="lifetime"
                        or raw.get("source")!="Facebook Graph API" or (not latest and local_day(sample["observed_at"])>end)):
                    continue
                for field in ("post_video_retention_graph","total_video_retention_graph"):
                    data=raw.get(field)
                    if field in graphs or not isinstance(data,dict) or raw.get("availability",{}).get(field)!="Reported":
                        continue
                    graphs[field]=True
                    for index,v in data.items():
                        if str(index).isdecimal() and len(str(index))<6 and obs.measurement(v):
                            details[str(k)]["graphs"].append({"API observed":sample["observed_at"],"Denominator":field,
                                                             "Interval index":int(index),"Source value":v})
        for observation in history:
            if local_day(observation["observed_at"])>end or observation.get("api_version")!="v26.0":
                continue
            raw=observation.get("metrics") or {}
            if raw.get("test") or raw.get("period","lifetime")!="lifetime":
                continue
            for field,state in (raw.get("availability") or {}).items():
                if field in (obs.FB if item["source"]=="facebook" else obs.IG):
                    statuses.setdefault(field,(state,observation["observed_at"]))
        details[str(k)]["field_status"]=statuses
        for label,cutoff in (("through",end),("latest",date.max)):
            measured={}
            for observation in history:
                if local_day(observation["observed_at"])<=cutoff:
                    for field,value in extra_samples(item["source"],observation).items():
                        measured.setdefault(field,(value,observation["observed_at"]))
            details[str(k)][label]=measured
    return jsonable_encoder(details)


def linked_posts(org, report):
    from backend.organic_scope import FB_VIEW
    records = [r for r in report["levels"]["Ads and creative"] if r.get("content_id") and r["current"]["rows"]]
    if not records:
        return []
    end = date.fromisoformat(report["scope"]["end"])
    sample = content_repository.social_coverage(org,date(2000,1,1),end,samples=True)
    pairs = []
    for row in records:
        target = str(row["content_id"])
        matches = [r for r in sample if r["external_id"]==target or r["external_id"].endswith("_"+target)]
        if len(matches)!=1:
            continue
        post = matches[0]
        values = post.get("samples",{})
        views,observed = values.get(FB_VIEW if post["source"]=="facebook" else "views",(None,None))
        combined,stamp = values.get("post_media_view",(None,None))
        paid = row["current"]["values"]
        pairs.append({"Account ID":row.get("account_id"), "Platform":post["source"].title(),"Platform ID":post["external_id"],"Ad ID":row["id"],
                      "Type":", ".join(row["current"]["types"]),"Evidence":row["basis"],
                      "Organic lifetime views":views,"Organic observed":str(observed) if observed else None,
                      "Combined lifetime views":combined,"Combined observed":str(stamp) if stamp else None,
                      "Paid impressions":paid["impressions"],"Paid clicks":paid["clicks"],"Paid spend CAD":paid["spend"],
                      "Paid conversations started":paid.get("messaging"),"Paid landing page views":paid.get("landing"),
                      "Paid website purchases":paid.get("website_purchases"),"Paid tagged visits":paid.get("visits"),
                      "Paid verified enquiries":paid.get("enquiries"),"Paid Shopify orders":paid.get("orders"),
                      "Paid Shopify sales CAD":paid.get("sales")})
    return pairs


from datetime import timedelta
from hashlib import sha256
import json
from pydantic import BaseModel, Field
from typing import Literal
from backend.metrics import previous_period
from backend.organic_scope import MEDIA, VIDEO, IMPRESSIONS, REACH


class Organic(BaseModel):
    start: date
    end: date
    lifetime: bool = False
    latest: bool = False
    snapshots: bool = False
    recent: bool = False
    platform: Literal["All Organic","Meta","Instagram","Facebook","Shopify Blog","Reddit"] = "All Organic"
    ids: list[str] = Field(default_factory=list,max_length=500)
    kinds: list[str] = Field(default_factory=list,max_length=100)


def project(f, catalog, details, page, current, prior, linked=(), errors=()):
    from frontend.organic_data import PLATFORMS, content_rows, metrics, scoped_items
    from frontend.organic_platform import platform_row, cohort_metadata
    from frontend.organic_conversions import attach
    start,end=f.start,f.end
    before,until=previous_period(start,end)
    items = [r for r in scoped_items(catalog["items"],f.platform)
             if (local_day(r.get("published_at")) or end)<=end]
    # Keep inactive publications in historical counts, once per Page/media identity.
    from backend.suite import POST_ALIASES
    inventory = {}
    for item in items:
        meta = details.get(item["id"],{}).get("metadata",{})
        key = item["id"]
        if item["source"] in ("facebook","instagram"):
            if str(meta.get("content_type","")).lower() in ("story","stories"):
                continue
            account = item.get("source_account","")
            post = item.get("external_id",key)
            if item["source"]=="facebook":
                post = post.removeprefix(account+"_")
                post = POST_ALIASES.get((account,post),post)
                if meta.get("content_type")=="reel" and meta.get("video_id"):
                    post = "reel:"+str(meta["video_id"])
            key = (item["source"],account,post)
        if key not in inventory or (item.get("active") and not inventory[key].get("active")):
            inventory[key] = item
    items = list(inventory.values())
    status = {i["id"]:i.get("active") for i in items}
    names = list(PLATFORMS) if f.platform=="All Organic" else ["Facebook","Instagram"] if f.platform=="Meta" else [f.platform]
    basis = "Lifetime Performance" if f.snapshots else "Selected Period Performance"
    options = {}
    def rows_for(first,last,data,previous=False, snapshots=False, latest=False):
        scope = [r for r in items if (local_day(r.get("published_at")) or last)<=last
                 and (not f.recent or (local_day(r.get("published_at")) or date.min)>=first)]
        rows = content_rows(scope,details,first,last,{}, "Lifetime Performance" if snapshots else "Selected Period Performance",
                            sources=catalog["sources"],latest=latest)
        output = []
        for r in rows:
            k = r["Content ID"]
            if r["Platform"] in ("Facebook","Instagram"):
                r["Publication status"] = "Previously published · unavailable" if status.get(k) is False else "Published"
            if not previous:
                options[k] = (r["Content"][:58],r["Content type"])
            if f.ids and k not in f.ids or f.kinds and r["Content type"] not in f.kinds:
                continue
            meta = details.get(k,{}).get("metadata",{})
            r["Full caption"] = meta.get("caption") or meta.get("message") or r["Content"]
            r["Content"] = r["Content"][:64]
            if snapshots:
                samples=details.get(k,{}).get("latest" if latest else "through",{})
                for field,(value,stamp) in samples.items():
                    if r["Platform"]=="Instagram":
                        label={"saved":"Saves","shares":"Shares","reach":REACH}.get(field)
                        if not label:
                            continue
                    else:
                        label=obs.FB.get(field,"Combined "+field.replace("_"," "))
                    r[label]=value
                    r[label+" observed (UTC)"]=stamp
                if samples and r.get("Data status")=="Unavailable":
                    r["Data status"]="Partial"
            attach(r,data,item=True)
            output.append(r)
        return output
    period = rows_for(start,end,current)
    lifetime = rows_for(start,end,current,snapshots=True)
    old = [] if f.lifetime else rows_for(before,until,prior,True)
    coverage, _ = obs.evaluate(period,details,start,end)
    historical, checkpoints = obs.evaluate(lifetime,details,start,end,True)
    earlier, _ = obs.evaluate(old,details,before,until)
    rows = lifetime if f.snapshots else period
    latest_metrics = []
    if f.snapshots and f.latest:
        rows = rows_for(start,end,current,snapshots=True,latest=True)
        latest_end=max([end]+[local_day(t) for r in rows for t,_ in details.get(r["Content ID"],{}).get("observations",[])])
        latest_metrics,_ = obs.evaluate(rows,details,start,latest_end,True)
    coverage = [dict(r,Basis=basis_name) for basis_name, records in (
        ("Selected period",coverage),("Lifetime",historical),("Previous period",earlier),("Latest available",latest_metrics)) for r in records]
    restricted = bool(f.ids or f.kinds or f.recent)
    def platforms(records,first,last,data):
        output = []
        for name in names:
            group = [r for r in records if r["Platform"]==name]
            if restricted and not group and (not f.recent or f.ids or f.kinds or name not in ("Facebook","Instagram")):
                continue
            ids = {r["Content ID"] for r in group}
            subset = [i for i in items if i["id"] in ids]
            r,series = platform_row(name,subset,details,{"page":[]} if restricted else page,catalog["sources"],
                               first,last,{} if restricted else data,{})
            r.pop("Export generated (UTC)",None)
            from frontend.organic_platform import CARD_SERIES
            from frontend.organic_data import days
            for metric,key in CARD_SERIES.items():
                if r.get(metric) is not None:
                    dates=days(first,last)
                    r[metric+" daily coverage"]=f"{sum(series.get(key,{}).get(d) is not None for d in dates)}/{len(dates)}"
            if restricted:
                r["Metric notes"]="Selected items only. Account-wide observations excluded."
                for key in ("Shopify orders","Shopify revenue","Verified organic enquiries","Tagged sessions","GA4 purchases"):
                    valid = [i[key] for i in group if i.get(key) is not None]
                    r[key]=sum(valid) if valid else None
                    r[key+" coverage"]=f"{len(valid)}/{len(group)}"
                if name!="Shopify Blog":
                    r["Website sessions"]=r["Tagged sessions"]
            if f.snapshots and first==start and name in ("Facebook","Instagram"):
                r.update(cohort_metadata(group,end,f.latest))
            for key in ("Qualified leads","Newsletter sign-ups","New customers"):
                r.setdefault(key,None)
            output.append(r)
        return output
    platforms_now = platforms(rows,start,end,current)
    previous = [] if f.lifetime else platforms(old,before,until,prior)
    ids = {r["Content ID"] for r in rows}
    scope=dict(start=str(start),end=str(end),previous_start=None if f.lifetime else str(before),
               previous_end=None if f.lifetime else str(until),timezone="America/Toronto",currency="CAD",
               basis="Lifetime activity" if f.lifetime else "Period activity",social_detail=basis,
               cutoff="Latest available" if f.latest else str(end),platform=f.platform,content=f.ids,formats=f.kinds,
               publication="In period" if f.recent else "All through end",sources="Meta, GA4, Search Console, Shopify, enquiry log")
    series=metrics([i for i in items if i["id"] in ids],details,page if not restricted and "Facebook" in names else None)
    if not restricted and "Facebook" in names and not series.get(VIDEO):
        # Preserve source-day observations through offset changes without combining scopes.
        offsets={r["reporting_offset"] for r in page["page"]}
        for offset in sorted(offsets):
            segment={"page":[r for r in page["page"] if r["reporting_offset"]==offset]}
            values=metrics([],details,segment).get(VIDEO)
            if values:
                series[f"{VIDEO} · UTC{offset}"]=values
    add_daily(series, [current], names, period, restricted)
    if not f.lifetime:
        add_daily(series, [prior], names, old, restricted)
    originals = {(r["Platform"], r["Platform ID"]):r for r in period if r["Platform ID"]}
    pairs = []
    for pair in linked:
        original = originals.get((pair["Platform"],pair["Platform ID"]))
        if original:
            pairs.append({**pair,"Original publication":original["Content"],
                          **{"Original · "+k:original.get(k) for k in
                             (MEDIA,"Combined views","Views through UTC","Combined Views through UTC",
                              "Tagged sessions","Verified organic enquiries","Shopify orders","Shopify revenue")}})
    links=[{**{k:r.get(k) for k in ("item_id","content_tag","campaign")},"url":export_link(r["url"])}
           for r in current.get("registered_links",[]) if r["item_id"] in ids]
    sources=[{k:r.get(k) for k in ("source","status","execution","last_success_at","finished_at","records",
                                    "last_skipped_at","latest_skip_reason","freshness")} for r in catalog["sources"]]
    for source in sources:
        window = next((x for x in current.get("coverage",[]) if x["source"]==source["source"]),None)
        if window:
            source.update({"Covered from":window.get("start_day"),"Covered through":window.get("end_day"),
                           "Full date coverage":window.get("complete")})
    result=dict(scope=scope,platforms=platforms_now,previous=previous,rows=rows,old=old,values=series,linked=pairs,
                links=links,options=options,sources=sources,errors=list(errors))
    result.update(availability=[{"Platform":row["Platform"],"Platform ID":row["Platform ID"],
                                 "Field":name,"Latest API status":status,"Checked UTC":stamp}
                                for row in period for name,(status,stamp) in
                                sorted(details.get(row["Content ID"],{}).get("field_status",{}).items())],
                  observed_summary=obs.summaries(period,lifetime,old),
                  timeline=list(obs.history_rows(period,details,start,end)),period=period,lifetime_rows=lifetime,checkpoints=checkpoints,coverage=coverage,
                  products=list(obs.groups(period,"Citizen reference")),formats=list(obs.groups(period,"Content type")),
                  themes=list(obs.groups(period,"Caption themes")))
    result["version"]=sha256(json.dumps(result,default=str,sort_keys=True).encode()).hexdigest()
    return result


def organic(org,f):
    from backend import meta_performance
    from backend.connectors.meta_ads import MetaAdsError
    from psycopg2 import Error
    from datetime import datetime
    from backend.organic_scope import REPORT_ZONE
    if not date(2000,1,1)<=f.start<=f.end<datetime.now(REPORT_ZONE).date():
        raise ValueError("Choose completed Toronto dates.")
    before,until=previous_period(f.start,f.end)
    first=f.start if f.lifetime else before
    catalog=jsonable_encoder(content_repository.catalog(org))
    details=history(org,first,f.end,latest=f.latest and f.snapshots)
    errors=[]
    def optional(label,fn,fallback):
        try:
            return jsonable_encoder(fn())
        except (Error,ValueError,MetaAdsError):
            errors.append(label+" unavailable")
            return fallback
    from backend import audience_response
    source_page=optional("Facebook Page",lambda:facebook_analytics.analytics(org,first,f.end),{"page":[]})
    page=organic_page(source_page)
    current=optional("Commerce",lambda:commerce.summary(org,f.start,f.end,organic_daily=True),{})
    prior={} if f.lifetime else optional("Previous commerce",lambda:commerce.summary(org,before,until,organic_daily=True),{})
    linked=optional("Paid comparison",lambda:meta_performance.report(org,meta_performance.Filters(start=f.start,end=f.end))["linked"],[])
    result=project(f,catalog,details,page,current,prior,linked,errors)
    if f.platform in ("All Organic","Facebook","Instagram","Meta"):
        from backend import suite,reel_report
        batches,labels=([],{})
        try:
            batches,labels=suite.load(org)
        except (Error, ValueError):
            result["errors"].append("Business Suite imports unavailable")
        try:
            delivery=suite.promotions(org,f.end)
        except (Error,ValueError,TypeError):
            delivery={}
            result["errors"].append("Promotion history unavailable")
        result["suite"]=jsonable_encoder(reel_report.build(result,details,batches,labels,f,delivery))
        reel_report.select_views(result,f)
        from backend.reel_report import qualify
        qualify(result)
        from backend import organic_engagement
        organic_engagement.apply(result,f.snapshots)
        audience_response.apply(result,audience_response.page_periods(source_page,f.start,f.end),f.snapshots)
        result["version"]=sha256(json.dumps(result,default=str,sort_keys=True).encode()).hexdigest()
    return result


COMPARISONS = ("Platforms","Reels","Individual content","Content formats","Citizen models","Caption themes","Promotion candidates","Original vs paid")
FIELDS = ("Content published","IG reach (scope unknown)",MEDIA,VIDEO,REACH,IMPRESSIONS,"Likes / Reactions","Comments","Shares","Saves",
          "Total engagements","Organic account interactions","Engagement rate","Link clicks","Website sessions",
          "Tagged sessions","Verified organic enquiries","Shopify orders","Shopify revenue","GA4 purchases",
          "Google organic search clicks","Qualified leads","Newsletter sign-ups","New customers")


def evidence(report,level,objective):
    from backend.meta_analysis import OBJECTIVES, SECTIONS
    if objective not in OBJECTIVES or level not in COMPARISONS:
        raise ValueError("Choose an objective and comparison.")
    scope=report["scope"]
    labels={}
    samples=[]
    if level=="Reels":
        items=[]
        reels=report.get("suite",{}).get("Reel performance",[])
        if len(reels)>40:
            raise ValueError("Filter to 40 or fewer Reels.")
        for i,r in enumerate(reels,1):
            alias=f"Reel {i}"
            labels[alias]=r["Content"]
            items.append({"alias":alias,"platform":r["Platform"],"format":r["Creative"],
                          "collection":r["Collection"],"themes":r["CTA / themes"],
                          "values":{k:v for k,v in r.items() if isinstance(v,(int,float))
                                    and k not in ("CSV unsplit views","IG all surfaces incl ads","Selected organic views","Selected paid views")
                                    and "unsplit" not in k
                                    and "reach" not in k.lower() and "scope unknown" not in k}})
        # All-surface counts overlap other platforms. Render them locally in a typed table.
        if not items:
            raise ValueError("No measured Reels for this selection.")
        return {"scope":{"basis":"Lifetime at observation. Spend and business outcomes use selected dates."},
                "limits":"Never interpret combined interactions as organic or add components to aggregate counts. Facebook API and CSV views overlap. Prefer direct API segments. Never infer missing segments or allocate differences.",
                "objective":objective,"comparison":level,"sections":SECTIONS,"items":items},labels
    records=report["platforms"] if level=="Platforms" else report["linked"] if level=="Original vs paid" else report["rows"]
    if level in ("Citizen models","Caption themes","Promotion candidates"):
        records = [r for r in report["period"] if r["Platform"] in ("Facebook","Instagram")]
    if not records or len(records)>40:
        raise ValueError("Choose between one and forty comparison items with available evidence.")
    for idx,r in enumerate(records,1):
        alias=f"Item {idx}"
        labels[alias]=r.get("Content") or r.get("Ad ID") or r["Platform"]
        known={"photo","video","image","article","reel","carousel","post","carousel_album","link","text"}
        kind=str(r.get("Content type")).lower()
        sample={"alias":alias,"platform":r["Platform"],"format":kind if kind in known else "unknown",
                "published":r.get("Publication date (UTC)"),"observed":r.get("Observed at (UTC)")}
        fields=FIELDS+("Age at observation (days)","Views per day","Engagements per day","Combined Views per day","Paid views",
                       "Combined link clicks","Paid conversations started","Paid landing page views","Paid verified enquiries",
                       "Paid Shopify orders","Paid Shopify sales CAD","Paid impressions","Paid clicks","Paid spend CAD","Organic lifetime views","Combined lifetime views","Combined views","Combined reactions","Combined comments","Combined shares")
        from backend.audience_response import fields as response_fields, CROSS, VIEWERS
        fields += (*response_fields(r["Platform"]=="Facebook"),CROSS,VIEWERS)
        fields += tuple(k for k in r if k.startswith("Selected combined "))
        sample["values"]={k:r[k] for k in fields if isinstance(r.get(k),(int,float))}
        sample["values"].pop("IG reach (scope unknown)",None)
        if level in ("Citizen models","Caption themes","Promotion candidates"):
            sample["basis"]="Selected-period observed spans"
        sample["coverage"]=r.get("Data status")
        if level=="Original vs paid":
            sample["original_period"] = {k:v for k,v in r.items() if k.startswith("Original · ") and isinstance(v,(float,int))}
        if level=="Platforms":
            sample["audience_response"] = [x for x in report.get("suite",{}).get("Audience response",[]) if x["Platform"]==r["Platform"]]
            sample["organic_engagement"] = [{k:v for k,v in x.items() if "unsplit" not in k and not k.startswith("Combined ")}
                for x in report.get("suite",{}).get("Engagement summary",[]) if x["Platform"]==r["Platform"]]
            if r["Platform"]=="Facebook":
                sample["combined_social"] = [{k:v for k,v in x.items() if k.startswith("Combined ")}
                    for x in report.get("suite",{}).get("Engagement summary",[]) if x["Platform"]=="Facebook"]
            sample["observed_subtotals"] = [x for x in report.get("observed_summary",[]) if x["Platform"]==r["Platform"]]
            sample["publication_views"] = [x for x in report.get("suite",{}).get("Publication views",[]) if x["Platform"]==r["Platform"]]
        if "Full caption" in r:
            if r["Platform"]=="Facebook":
                sample["paid_view_span"]=[r.get("Paid views from UTC"),r.get("Paid views through UTC")]
                sample["view_sources"]=[r.get("Organic view source"),r.get("Paid view source"),r.get("View reconciliation")]
            sample.update(obs.features(r["Full caption"]))
            sample["view_span"] = [r.get("Views from UTC"),r.get("Views through UTC")]
            sample["combined_span"] = [r.get("Combined Views from UTC"),r.get("Combined Views through UTC")]
        if level=="Platforms":
            sample["previous"] = next(({k:p[k] for k in fields if isinstance(p.get(k),(int,float))}
                                       for p in report["previous"] if p["Platform"]==r["Platform"]),{})
        samples.append(sample)
    if not any(set(r["values"])-{"Age at observation (days)"} or r.get("observed_subtotals") for r in samples):
        raise ValueError("No measured values in this selection.")
    return {"scope":{k:v for k,v in scope.items() if k not in ("content","formats")},"objective":objective,
            "comparison":level,"sections":SECTIONS,"items":samples,
            "limits":"Never count combined or all-surface views as organic or add overlapping sources. Lifetime readings are not period activity. Disclose partial coverage and CSV age. Facebook Page video, post views and search impressions are distinct. "
            "Never infer missing Facebook view buckets, allocate differences or add paid or organic views to combined views. Never treat combined or unknown reach and interactions as organic. Never sum or subtract reach or add components to totals. "
            "GA4 article engagement uses sessions, social engagement uses compatible views. Shopify uses tagged last visits. "
            "Compare formats, Citizen references and caption themes only across similar ages, scopes and spans. Give sample sizes. "
            "Treat themes as hypotheses. Never recommend boosting on lifetime totals or mixed delivery alone. "
            "Require comparable organic rates, coverage and outcome signals. Never infer enquiries or leads from messages. Missing data and costs are unknown."}, labels


def export_link(url):
    from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit
    parsed=urlsplit(url)
    if parsed.scheme!="https" or parsed.netloc.lower() not in {"www.okoostore.com","okoostore.com"}:
        return None
    keep={"variant","utm_medium","utm_source","utm_campaign","utm_content","utm_term"}
    return urlunsplit(parsed._replace(query=urlencode([(k,v) for k,v in parse_qsl(parsed.query) if k in keep]),fragment=""))


def add_daily(series, periods, names, rows, restricted):
    """Use the same attribution gates as platform and content totals, once per day."""
    from backend.organic_outcomes import outcomes
    for data in periods:
        groups=defaultdict(lambda:defaultdict(list))
        for source,field in (("orders","order_day"),("channel_ga4","day"),("enquiries","day")):
            for row in data.get(source,[]):
                if row.get(field):
                    groups[str(row[field])][source].append(row)
        for day,sources in groups.items():
            sample={**data,**{k:sources[k] for k in ("orders","channel_ga4","enquiries")}}
            for name in names:
                if name=="Reddit":
                    continue
                identifiers={r["Platform ID"] for r in rows if r["Platform"]==name and r["Platform ID"]} if restricted else {None}
                records=[outcomes(sample,name,k) for k in identifiers]
                for field in ("Tagged sessions","Verified organic enquiries","Shopify orders","Shopify revenue"):
                    valid=[r[field] for r in records if r.get(field) is not None]
                    if valid:
                        series.setdefault(name+" · "+field,{})[day]=sum(valid)
