"""Read-only helpers for stored performance. No customer identifiers."""
from collections import defaultdict
from datetime import date
from fastapi.encoders import jsonable_encoder

from backend.repositories import database
from backend.organic_scope import projected_details, organic_page, local_day
from backend import content_repository, facebook_analytics, commerce


def history(org, first, end):
    from backend.overview_samples import extra_samples
    with database() as cur:
        cur.execute("""select id,source,external_id,data,published_at from marketing_content_items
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
        details[str(k)] = projected_details(dict(source=item["source"],daily=daily[k],metadata=metadata,history=history,
                                                snapshots=[],links=[]),end)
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
                      "Paid impressions":paid["impressions"],"Paid clicks":paid["clicks"],"Paid spend CAD":paid["spend"]})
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
    platform: Literal["All Organic","Instagram","Facebook","Shopify Blog","Reddit"] = "All Organic"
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
    names = list(PLATFORMS) if f.platform=="All Organic" else [f.platform]
    basis = "Lifetime Performance" if f.snapshots else "Selected Period Performance"
    options = {}
    def rows_for(first,last,data,previous=False):
        scope = [r for r in items if (local_day(r.get("published_at")) or last)<=last
                 and (not f.recent or (local_day(r.get("published_at")) or date.min)>=first)]
        rows = content_rows(scope,details,first,last,{}, "Selected Period Performance" if previous else basis,
                            sources=catalog["sources"],latest=f.latest)
        output = []
        for r in rows:
            k = r["Content ID"]
            if not previous:
                options[k] = (r["Content"][:58],r["Content type"])
            if f.ids and k not in f.ids or f.kinds and r["Content type"] not in f.kinds:
                continue
            meta = details.get(k,{}).get("metadata",{})
            r["Full caption"] = meta.get("caption") or meta.get("message") or r["Content"]
            r["Content"] = r["Content"][:64]
            if f.snapshots and not previous:
                samples=details.get(k,{}).get("latest" if f.latest else "through",{})
                for field,(value,stamp) in samples.items():
                    if r["Platform"]=="Instagram":
                        label={"saved":"Saves","shares":"Shares","reach":REACH}.get(field)
                        if not label:
                            continue
                    else:
                        label={"post_media_view_paid":"Paid views","post_media_view":"Combined views",
                               "post_total_media_view_unique":"Combined unique viewers"}.get(field,"Combined "+field.replace("_"," "))
                    r[label]=value
                    r[label+" observed (UTC)"]=stamp
                if samples and r.get("Data status")=="Unavailable":
                    r["Data status"]="Partial"
            attach(r,data,item=True)
            output.append(r)
        return output
    rows = rows_for(start,end,current)
    old = [] if f.lifetime else rows_for(before,until,prior,True)
    restricted = bool(f.ids or f.kinds or f.recent)
    def platforms(records,first,last,data):
        output = []
        for name in names:
            group = [r for r in records if r["Platform"]==name]
            if restricted and not group:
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
    add_daily(series, [current,prior], names, rows, restricted)
    pairs=[r for r in linked if any(i["Platform ID"]==r["Platform ID"] and i["Platform"]==r["Platform"] for i in rows)]
    links=[{**{k:r.get(k) for k in ("item_id","content_tag","campaign")},"url":export_link(r["url"])}
           for r in current.get("registered_links",[]) if r["item_id"] in ids]
    sources=[{k:r.get(k) for k in ("source","status","last_success_at","finished_at","records")} for r in catalog["sources"]]
    result=dict(scope=scope,platforms=platforms_now,previous=previous,rows=rows,old=old,values=series,linked=pairs,
                links=links,options=options,sources=sources,errors=list(errors))
    result["version"]=sha256(json.dumps(result,default=str,sort_keys=True).encode()).hexdigest()
    return result


def organic(org,f):
    from backend import meta_performance
    from backend.connectors.meta_ads import MetaAdsError
    from psycopg2 import Error
    from datetime import datetime
    from backend.organic_scope import REPORT_ZONE
    if not date(2000,1,1)<=f.start<=f.end<=datetime.now(REPORT_ZONE).date():
        raise ValueError("Choose valid Toronto dates.")
    before,until=previous_period(f.start,f.end)
    first=f.start if f.lifetime else before
    catalog=jsonable_encoder(content_repository.catalog(org))
    details=history(org,first,f.end)
    errors=[]
    def optional(label,fn,fallback):
        try:
            return jsonable_encoder(fn())
        except (Error,ValueError,MetaAdsError):
            errors.append(label+" unavailable")
            return fallback
    page=optional("Facebook Page",lambda:organic_page(facebook_analytics.analytics(org,first,f.end)),{"page":[]})
    current=optional("Commerce",lambda:commerce.summary(org,f.start,f.end,organic_daily=True),{})
    prior={} if f.lifetime else optional("Previous commerce",lambda:commerce.summary(org,before,until,organic_daily=True),{})
    linked=optional("Paid comparison",lambda:meta_performance.report(org,meta_performance.Filters(start=f.start,end=f.end))["linked"],[])
    return project(f,catalog,details,page,current,prior,linked,errors)


COMPARISONS = ("Platforms","Individual content","Content formats","Original vs paid")
FIELDS = ("Content published",MEDIA,VIDEO,REACH,IMPRESSIONS,"Likes / Reactions","Comments","Shares","Saves",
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
    records=report["platforms"] if level=="Platforms" else report["linked"] if level=="Original vs paid" else report["rows"]
    if not records or len(records)>40:
        raise ValueError("Choose between one and forty comparison items with available evidence.")
    for idx,r in enumerate(records,1):
        alias=f"Item {idx}"
        labels[alias]=r.get("Content") or r.get("Ad ID") or r["Platform"]
        known={"photo","video","image","article","reel","carousel","post","carousel_album","link","text"}
        kind=str(r.get("Content type")).lower()
        sample={"alias":alias,"platform":r["Platform"],"format":kind if kind in known else "unknown",
                "published":r.get("Publication date (UTC)"),"observed":r.get("Observed at (UTC)")}
        fields=FIELDS+("Paid impressions","Paid clicks","Paid spend CAD","Organic lifetime views","Combined lifetime views","Combined views","Combined reactions","Combined comments","Combined shares")
        sample["values"]={k:r[k] for k in fields if isinstance(r.get(k),(int,float))}
        sample["coverage"]=r.get("Data status")
        if level=="Platforms":
            sample["previous"] = next(({k:p[k] for k in fields if isinstance(p.get(k),(int,float))}
                                       for p in report["previous"] if p["Platform"]==r["Platform"]),{})
        samples.append(sample)
    if not any(r["values"] for r in samples):
        raise ValueError("No measured values in this selection.")
    return {"scope":{k:v for k,v in scope.items() if k not in ("content","formats")},"objective":objective,
            "comparison":level,"sections":SECTIONS,"items":samples,
            "limits":"Combined means paid and organic together. Never count it as organic-only. Only reported values. Facebook Page video, post views and search impressions are distinct. "
            "GA4 article engagement uses sessions, social engagement uses compatible views. Shopify uses tagged last visits. "
            "Compare formats within platform and similar observation ages only. Missing data and costs are unknown."}, labels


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
