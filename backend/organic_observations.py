"""Measure net counter movement only over observed spans, never backcast."""
from backend import audience_response as audience
from backend.reel_fields import IG_TIME, SUPPLEMENT, FB_EXTRA, AUDIENCE
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from statistics import median
import re

from backend.organic_scope import FB_VIEW, MEDIA, REACH, REPORT_ZONE, measurement, social_metrics, utc
from backend.overview_samples import extra_samples

IG = {"views": MEDIA, "likes": "Likes / Reactions", "comments": "Comments",
      "total_interactions": "Total engagements", "saved": "Saves", "shares": "Shares", "reach": REACH}
FB = {"likes_including_care":"Combined likes including care", "social_interactions":"Combined social interactions", FB_VIEW: MEDIA, "post_media_view": "Combined views", "post_media_view_paid": "Paid views",
      "post_total_media_view_unique": "Combined unique viewers", "reactions": "Combined reactions",
      "comments": "Combined comments", "shares": "Combined shares", "post_clicks": "Combined post clicks",
      "link_clicks": "Combined link clicks", "total_interactions": "Combined interactions"}
VIDEO = {"fb_reels_total_plays":"Combined Reel plays", "post_video_view_time":"Combined watch time (ms)",
         "post_video_avg_time_watched":"Combined average watch time (ms)"}
VIDEO.update(FB_EXTRA)
FB.update(VIDEO)
FB.update(AUDIENCE)
NON_ADDITIVE = {REACH, "Combined unique viewers", "Combined average watch time (ms)"}
IG.update(IG_TIME)
IG.update(SUPPLEMENT)
NON_ADDITIVE.update(v for k,v in SUPPLEMENT.items() if k not in ("total_likes","total_comments","total_views","facebook_views"))
NON_ADDITIVE.update(FB_EXTRA.values())
NON_ADDITIVE.add("API average (ms)")
WINDOWS = (1, 6, 24, 48, 72, 168, 336, 720)
OBJECTIVES = {
    "Awareness": "Organic, combined and all-surface views overlap. Never sum Viewers.",
    "Engagement": "Interactions / views from matched observations. Facebook combined includes paid.",
    "Traffic": "Link CTR requires impressions. Tagged GA4 sessions are visits, not clicks.",
    "Customer acquisition": "Verified organic enquiries / matched organic views. Messages and qualified leads are separate.",
    "Sales": "Shopify eligible orders and CAD sales by unique tag. Do not add platform purchases.",
}


def observations(source, history, end):
    if source not in ("facebook", "instagram"):
        return []
    labels = FB if source == "facebook" else IG
    result = []
    for row in history:
        stamp = utc(row["observed_at"])
        if not stamp or stamp.astimezone(REPORT_ZONE).date() > end:
            continue
        values = {**social_metrics(source, row), **extra_samples(source, row)}
        raw = row.get("metrics") or {}
        if (source=="facebook" and row.get("api_version")=="v26.0" and row.get("platform",source)==source
                and not row.get("test") and not raw.get("test") and row.get("period","lifetime")=="lifetime"
                and raw.get("source")=="Facebook Graph API"
                and raw.get("period")=="lifetime" and raw.get("object_type")=="post"):
            for field in (*VIDEO,*AUDIENCE,"likes_including_care","social_interactions"):
                if measurement(raw.get(field)) and raw.get("availability",{}).get(field)=="Reported":
                    values[field] = raw[field]
        if (source=="instagram" and row.get("api_version")=="v26.0" and raw.get("source")=="Instagram Graph API"
                and raw.get("period")=="lifetime" and not row.get("test") and not raw.get("test")
                and row.get("period","lifetime")=="lifetime" and row.get("platform",source)==source and raw.get("object_type","media")=="media"):
            for field in (*IG_TIME,*SUPPLEMENT):
                if raw.get("availability",{}).get(field)=="Reported" and measurement(raw.get(field)):
                    values[field]=raw[field]
        if values:
            result.append((stamp.isoformat(), {labels[k]: v for k, v in values.items() if k in labels}))
    return sorted(result, key=lambda r: r[0])


def features(caption):
    models = sorted(set(re.findall(r"\b[A-Z]{2,3}\d{4}-\d{2}[A-Z]\b", caption.upper())))
    if not models:
        families = ("Tsuki-yomi", "Calendrier", "Promaster Dive", "Promaster Land", "Skyhawk",
                    "Tsuyosa", "Zenshin", "Attesa", "Series 8", "Promaster", "Axiom", "Corso")
        models = [name for name in families if re.search(r"\b"+name.replace("-", "[- ]")+r"\b",caption,re.I)]
        if len(models)>1 and "Promaster" in models:
            models.remove("Promaster")
    themes = [name for name, pattern in (
        ("Question", r"\?"), ("Message CTA", r"\b(dm|message|contact)\b"),
        ("Shopping CTA", r"\b(shop|buy|order)\b"), ("Offer", r"\b(sale|save|discount)\b"),
        ("Features", r"\b(titanium|sapphire|eco-drive|automatic|resistant)\b"))
        if re.search(pattern, caption, re.I)]
    return {"Citizen reference": ", ".join(models) or None,
            "Caption themes": ", ".join(themes) or None, "Caption characters": len(caption)}


def measure(row, samples, first, end, lifetime=False):
    """Each metric has independent endpoints. Declines may be removals or corrections."""
    published = utc(row.get("Publication date (UTC)"))
    lower = datetime.combine(first, time.min, REPORT_ZONE).astimezone(timezone.utc)
    upper = datetime.combine(end + timedelta(days=1), time.min, REPORT_ZONE).astimezone(timezone.utc)
    by_key = defaultdict(list)
    for stamp, values in sorted(samples,key=lambda s:s[0]):
        t = utc(stamp)
        if not t or t >= upper or (published and t < published) or (not lifetime and t < lower):
            continue
        for k, v in values.items():
            by_key[k].append((t, v))
    spans, audit = {}, []
    labels = IG if row["Platform"] == "Instagram" else FB
    for k in labels.values():
        points = by_key[k]
        if not lifetime or samples:
            row[k] = None
        if not points:
            audit.append({"Metric":k,"Coverage":"No verified reading", "Observations":0})
            continue
        last, value = points[-1]
        begin = published
        status = "Lifetime at observation"
        if not lifetime:
            if k in NON_ADDITIVE:
                audit.append({"Metric":k,"Coverage":"Lifetime only, non-additive","Observations":len(points)})
                continue
            if published and published >= lower:
                status = "Since publication through observation"
            else:
                if len(points) < 2 or last <= points[0][0]:
                    audit.append({"Metric":k,"Coverage":"Missing baseline","Through UTC":last.isoformat(),"Observations":len(points)})
                    continue
                begin, baseline = points[0]
                if value < baseline:
                    audit.append({"Metric": k, "Coverage": "Counter declined, change unavailable",
                                  "From UTC": begin.isoformat(), "Through UTC": last.isoformat()})
                    continue
                value -= baseline
                status = "Net change between observations"
                if any(b[1] < a[1] for a, b in zip(points, points[1:])):
                    status += " (intermediate decline, endpoints only)"
        row[k] = value
        if k in ("Combined reactions","Combined comments","Combined shares","Combined social interactions",
                 "Combined likes including care","Combined post clicks","Combined link clicks"):
            row[k+" UTC"] = last.isoformat()
        if k == "Paid views":
            row["Paid views from UTC"] = begin.isoformat() if begin else None
            row["Paid views through UTC"] = last.isoformat()
            row["Paid view source"] = "Graph API"
        spans[k] = (begin, last)
        audit.append({"Metric": k, "Value": value, "Coverage": status,
                      "From UTC": begin.isoformat() if begin else None, "Through UTC": last.isoformat(),
                      "Age in days": (last-published).total_seconds()/86400 if published else None,
                      "Observations": len(points)})
    audience.calculate(row,spans)
    if not lifetime:
        audience.matched_period(row,by_key,published,lower)
    if spans:
        row["Data status"] = "Observed lifetime" if lifetime else "Partial · observed span"
        if not lifetime:
            row["Metric notes"] = "Net movement within selected dates. See metric coverage for exact endpoints."
            if any("decline" in m["Coverage"] for m in audit):
                row["Metric notes"] += " Counter correction detected. Check endpoints before comparing."
            row["Visibility definition"] = "Observed change only. Combined includes paid."
        else:
            row["Metric notes"] = "Latest verified value per field through cutoff. See metric coverage for timestamps."
            row["Visibility definition"] = "Lifetime at observation. Combined includes paid."
            if MEDIA not in spans:
                row["Visibility definition"] += " Organic view split unavailable."
        if any(k.startswith("Combined ") for k in spans):
            row["Performance scope"] = "Separate combined and organic columns"
        latest = max(b for a,b in spans.values())
        row["Observed at (UTC)"] = latest.isoformat()
        row["First measurement (UTC)"] = min(b for a,b in spans.values()).isoformat()
        row["Last measurement (UTC)"] = latest.isoformat()
        row["Age at observation (days)"] = (latest-published).total_seconds()/86400 if published else None
    for prefix, views, interactions in (("", MEDIA, "Total engagements"),
                                        ("Combined ", "Combined views", "Combined interactions")):
        if prefix and row["Platform"] != "Facebook":
            continue
        for k, name in ((views,"Views"),(interactions,"Engagements")):
            a,b = spans.get(k,(None,None))
            days = (b-a).total_seconds()/86400 if a and b else None
            if k == interactions and b:
                row[prefix+"Interactions from UTC"] = a.isoformat() if a else None
                row[prefix+"Interactions through UTC"] = b.isoformat()
            row[prefix+name+" per day"] = row[k]/days if days and days>0 else None
            if k == views and b:
                row[prefix+"Views from UTC"] = a.isoformat() if a else None
                row[prefix+"Views through UTC"] = b.isoformat()
        matched = views in spans and spans.get(interactions)==spans[views] and row.get(views)
        row[prefix+"Engagement rate"] = row[interactions]/row[views] if matched else None
        if matched and not prefix:
            row["Engagement rate definition"] = "Reported interactions / organic views at matching endpoints"
    # Do not divide date-grained outcomes by an incomplete counter span.
    row["Organic link CTR"] = None
    row["Product enquiry rate"] = None
    # The current connectors supply lifetime counters only. Daily outcome logs
    # must have complete matching dates before being used as a numerator.
    if not lifetime:
        for numerator,denominator,label in (("Verified organic enquiries",MEDIA,"Product enquiry rate"),
                                             ("Link clicks","Organic impressions","Organic link CTR")):
            if (row.get(denominator+" daily coverage")==f"{(end-first).days+1}/{(end-first).days+1}"
                    and measurement(row.get(numerator)) and row.get(denominator)):
                row[label] = row[numerator]/row[denominator]
    row["Counter coverage"] = f"{len(spans)} measured fields"
    row["Rate limitations"] = "CTR needs organic impressions. Date-only enquiries need matched full-day organic views."
    row["Organic messaging conversations"] = None
    row["Qualified leads"] = None
    return audit


def windows(row, samples, end):
    pub = utc(row.get("Publication date (UTC)"))
    cutoff = datetime.combine(end+timedelta(days=1), time.min, REPORT_ZONE)
    for hours in (*WINDOWS, None):
        target = pub + timedelta(hours=hours) if pub and hours else None
        eligible = [(utc(t),v) for t,v in samples if utc(t)<cutoff and (not pub or utc(t)>=pub)
                    and (not hours or target and utc(t)<=target)]
        stamp, values = eligible[-1] if eligible else (None,{})
        status = ("Unavailable" if not stamp else "Lifetime" if not hours else
                  "Exact" if stamp==target else "Incomplete · observed before boundary")
        if hours and target and target>=cutoff:
            status = "Incomplete · window still open at cutoff"
        yield {"Window": {1:"1 hour",6:"6 hours",48:"48 hours",336:"14 days",24:"24 hours",72:"72 hours",168:"7 days",720:"30 days",None:"Lifetime"}[hours],
               "Status":status, "Target UTC":target.isoformat() if target else None,
               "Observed UTC":stamp.isoformat() if stamp else None,
               "Actual hours":(stamp-pub).total_seconds()/3600 if stamp and pub else None,
               **{("Observed "+k):v for k,v in values.items()}}


def evaluate(rows, details, start, end, lifetime=False):
    audit, checkpoints = [], []
    first_day = str(start)
    for row in rows:
        if row["Platform"] not in ("Facebook","Instagram"):
            continue
        info = details.get(row["Content ID"], {})
        samples = info.get("observations", [])
        row.update(features(row.get("Full caption") or ""))
        row["Creative match"] = "Unverified"
        row["Published in period"] = first_day <= (row.get("Publication date (Toronto)") or "") <= str(end) if row.get("Publication date (Toronto)") else None
        key = {k:row.get(k) for k in ("Platform","Platform ID","Publication date (UTC)")}
        for metric in measure(row,samples,start,end,lifetime):
            audit.append({**key, **metric})
        if lifetime:
            checkpoints.extend({**key,**w} for w in windows(row,samples,end))
    # Exact, substantial matching captions near publication are a copy signal only.
    copies = defaultdict(list)
    for r in rows:
        caption = " ".join((r.get("Full caption") or "").casefold().split())
        if len(caption)>=48 and utc(r.get("Publication date (UTC)")) and r["Platform"] in ("Facebook","Instagram"):
            copies[caption].append(r)
    for group in copies.values():
        if len(group)==2 and group[0]["Platform"]!=group[1]["Platform"]:
            a,b = (utc(r["Publication date (UTC)"]) for r in group)
            if abs(a-b)<=timedelta(days=1):
                for r,other in zip(group,reversed(group)):
                    r["Matching copy on other platform"] = other["Platform ID"]
    return audit, checkpoints


def groups(rows, dimension):
    buckets = defaultdict(list)
    for row in rows:
        if row["Platform"] in ("Facebook","Instagram"):
            buckets[row["Platform"], row.get(dimension)].append(row)
    for (platform, name), records in buckets.items():
        result = {"Platform":platform, dimension:name, "Publications in sample":len(records),
                  "Published in period":sum(r["Published in period"] for r in records)
                      if all(r.get("Published in period") is not None for r in records) else None}
        for key in (MEDIA,"Combined views","Paid views","Total engagements","Combined reactions",
                    "Tagged sessions","Verified organic enquiries","Shopify orders","Shopify revenue"):
            values = [r[key] for r in records if r.get(key) is not None]
            result[key] = sum(values) if values else None
            result[key+" coverage"] = f"{len(values)}/{len(records)}"
        for key in ("Age at observation (days)", "Views per day", "Combined Views per day",
                    "Engagements per day", "Engagement rate"):
            values = [r[key] for r in records if r.get(key) is not None]
            result["Median "+key] = median(values) if values else None
            result[key+" sample"] = len(values)
        result.update(audience.summary(records,platform))
        yield result


def summaries(period, lifetime, previous):
    output = []
    for label, rows in (("Period observed",period), ("Lifetime through end",lifetime), ("Previous observed",previous)):
        for group in groups(rows,"Platform"):
            output.append({"Basis":label,**group})
    return output


def history_rows(rows, details, first, end):
    for row in rows:
        for stamp,values in details.get(row["Content ID"],{}).get("observations",[]):
            observed = utc(stamp)
            if first<=observed.astimezone(REPORT_ZONE).date()<=end:
                published = utc(row.get("Publication date (UTC)"))
                yield {"Platform":row["Platform"], "Platform ID":row["Platform ID"], "Observed UTC":stamp,
                       "Age (hours)":(observed-published).total_seconds()/3600 if published else None, **values}
