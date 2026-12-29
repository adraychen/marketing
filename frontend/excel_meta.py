"""Business-facing Meta Ads Excel projection of previously aggregated facts."""
from collections import defaultdict
from urllib.parse import parse_qsl, urlsplit
import re

from backend.organic_observations import features
from frontend.excel_reports import context, days, pick, present, ranking, safe_url, summary_header, words

METRICS={"spend":"Spend CAD","impressions":"Impressions","reach":"Reach","frequency":"Frequency",
         "clicks":"All clicks","inline_link_clicks":"Link clicks","ctr":"CTR","link_ctr":"Link CTR",
         "cpc":"CPC CAD","link_cpc":"Link CPC CAD","cpm":"CPM CAD","landing":"Landing page views",
         "visits":"GA4 sessions","video":"Video views","product_views":"Product views","carts":"Adds to cart",
         "checkouts":"Checkouts","messaging":"Messaging conversations","enquiries":"Verified enquiries",
         "website_purchases":"Meta purchases","website_purchase_value":"Meta purchase value CAD",
         "meta_cpa":"Meta CPA CAD","meta_roas":"Meta ROAS","orders":"Shopify orders","sales":"Shopify revenue CAD",
         "shop_cpa":"Shopify cost per order CAD","shop_roas":"Shopify ROAS"}


def metrics(r):
    return {label:r.get(k) for k,label in METRICS.items()}


def coverage(r):
    partial=words([METRICS[k] for k in r.get("current_partial",[]) if k in METRICS])
    return ("Full dates" if r.get("current_complete") else "Partial dates") + (" · Partial "+partial if partial else "")


def targeting(t):
    geo=t.get("geo_locations") or {}
    places=words([*geo.get("countries",[]),*(x.get("name") for k in ("cities","regions") for x in geo.get(k,[]))])
    interests=words(i.get("name") for group in [t,*t.get("flexible_spec",[])] for i in group.get("interests",[]))
    placements=words(f"{k.removesuffix('_positions')} · {words(v)}" for k,v in t.items() if k.endswith("_positions") and v)
    return {"Configured geography":places,"Minimum age":t.get("age_min"),"Maximum age":t.get("age_max"),
            "Gender":words({0:"All",1:"Men",2:"Women"}.get(x) for x in t.get("genders",[])),
            "Audience type":"Custom audience" if t.get("custom_audiences") else None,
            "Interests":interests,"Placement settings":placements or words(t.get("publisher_platforms"))}


def copy_fields(ad):
    c=ad.get("creative") or {}
    spec=c.get("object_story_spec") or {}
    data=next((spec[k] for k in ("link_data","video_data","photo_data","template_data") if spec.get(k)),{})
    action=data.get("call_to_action") or {}
    assets=c.get("asset_feed_spec") or {}
    def text(field,*values):
        return "\n".join(dict.fromkeys(s for s in [*values,*(a.get("text") for a in assets.get(field,[]))] if s)) or None
    body=text("bodies",c.get("body"),data.get("message"))
    title=text("titles",c.get("title"),data.get("name"),data.get("title"))
    target=safe_url(data.get("link") or (action.get("value") or {}).get("link") or c.get("link_url")
                    or next((v.get("website_url") for v in assets.get("link_urls",[]) if v.get("website_url")),None))
    params=dict(parse_qsl(urlsplit(target or "").query))
    params.update(parse_qsl(c.get("url_tags") or ""))
    result={"Primary text":body,"Headline":title,"Description":text("descriptions",data.get("description"),c.get("description")),
            "Call to action":c.get("call_to_action_type") or action.get("type") or words(assets.get("call_to_action_types")),
            "Destination URL":target,"Publication URL":safe_url(c.get("instagram_permalink_url") or c.get("permalink_url")),
            "Creative URL":safe_url(c.get("image_url") or c.get("thumbnail_url"))}
    for k in ("source","medium","campaign","content","term"):
        result["UTM "+k]=params.get("utm_"+k)
    return result


def product(text):
    reference=features(text)["Citizen reference"]
    match=re.search(r"\b(Tsuki[- ]?yomi|Promaster(?: Dive| Land)?|Zenshin|Tsuyosa|Calendrier|Attesa|Skyhawk|Series 8|Axiom|Corso)\b",text,re.I)
    return {"Collection candidate":match[0] if match else None,"Reference candidate":reference}


def budget(row):
    for k in ("daily_budget","lifetime_budget"):
        if str(row.get(k,"")).isdigit() and int(row[k])>0:
            return {"Budget CAD":int(row[k])/100,"Budget type":k.split("_")[0].title()}
    return {}


def tables(scope,sheets):
    notes=context(scope)
    accounts=sheets.get("Account coverage",[])
    notes["Accounts"]=words(a["account_id"] for a in accounts) or scope.get("account_id")
    total=sheets["Performance summary"][0]
    def detail(level):
        return [r for r in sheets[level] if r["item"]!="Total" and (r["current_rows"] or
                any(r.get(k) for k in ("orders","sales","visits","enquiries")))]
    if "delivery_through" not in scope and accounts:
        notes["Delivery through"]=min([str(scope["end"])]+[str(a["end"]) for a in accounts])
    summary=summary_header(notes)
    for key,label in METRICS.items():
        if total.get(key) is not None or total.get(key+"_previous") is not None:
            summary.append({"Section":"Performance","Metric":label,"Current period":total.get(key),
                "Previous period":total.get(key+"_previous"),"Change":total.get(key+"_change"),
                "Change %":total.get(key+"_change_pct"),
                "Coverage":"Partial" if key in total["current_partial"] else "Reported" if total.get(key) is not None else "Unavailable"})
    for level in ("Campaigns","Ads and creative"):
        summary.append({"Section":"Delivery","Metric":level+" with delivery",
                        "Current period":sum(bool(r["current_rows"]) for r in detail(level)) if total["current_rows"] or total["current_complete"] else None,
                        "Coverage":coverage(total)})
    for r in detail("Ad types"):
        summary.append({"Section":"Ad type","Metric":r["item"]+" spend CAD","Current period":r.get("spend"),
                        "Previous period":r.get("spend_previous"),"Change":r.get("spend_change"),
                        "Change %":r.get("spend_change_pct"),"Coverage":coverage(r)})
    if any(r.get("previous_partial") or not r.get("previous_complete") for r in (total,)) and scope.get("previous_start"):
        notes["Prior coverage"]="Previous measurements may be partial. Only verified comparable changes are shown."
    platforms=[]
    for r in detail("Platforms"):
        platforms.append({"Account":r["account_id"],"Platform":r["platform"],**metrics(r),
            "Spend share %":r["spend"]/total["spend"] if total.get("spend") and r.get("spend") is not None else None,
            "Coverage":coverage(r)})
    delivered=defaultdict(list)
    by_day=defaultdict(list)
    for d in sheets["Ad delivery"]:
        by_day[d["day"]].append(d)
        for k in ("campaign_id","adset_id","ad_id"):
            delivered[k,d.get(k)].append(d["day"])
    levels={"Campaigns":("Campaign","campaign_id"),"Ad sets":("Ad set","adset_id"),"Ads and creative":("Ad","ad_id")}
    settings={level:{str(row["id"]):row for row in sheets[level+" settings"]} for level in levels}
    outputs={}
    sales=[]
    for level,(title,idkey) in levels.items():
        output=[]
        for r in detail(level):
            item=settings[level].get(str(r[idkey]),{})
            entry={"Account":r.get("account_id")}
            for parent,(label,key) in levels.items():
                entry[label]=r["item"] if parent==level else settings[parent].get(str(r.get(key)),{}).get("name")
                entry[label+" ID"]=r.get(key)
                if parent==level:
                    break
            dates=delivered[idkey,r[idkey]]
            entry.update({"Status":r.get("status"),"Ad type":words(r["current_types"]),"Objective":words(r["current_objectives"]),
                          "First delivery date":min(dates,default=None),"Last delivery date":max(dates,default=None),
                          "Attribution window":words(r["current_settings"])})
            if level=="Ads and creative":
                entry.update({"Publication ID":r.get("content_id") or item.get("content_id"),
                              "Format":item.get("creative_format"),**copy_fields(item)})
            else:
                entry.update({"Scheduled start":item.get("start_time"),"Scheduled end":item.get("stop_time") or item.get("end_time"),
                              **budget(item)})
                if level=="Ad sets":
                    entry.update({"Optimization":item.get("optimization_goal"),**targeting(item.get("targeting") or {})})
            entry.update(product(" ".join(str(entry.get(k) or "") for k in ("Campaign","Ad","Primary text","Headline"))))
            entry.update(metrics(r))
            entry["Coverage"]=coverage(r)
            if level=="Campaigns":
                for k in ("spend","link_ctr","link_cpc","website_purchase_value","sales","meta_roas"):
                    entry["Previous "+METRICS[k]]=r.get(k+"_previous")
                    entry[METRICS[k].replace(" CAD","")+" change %"]=r.get(k+"_change_pct")
            output.append(entry)
            if level=="Ads and creative":
                sales.append({"Start":scope["start"],"End":scope["end"],"Channel":scope["platform"],
                              **pick(entry,"Account","Campaign","Ad set","Ad","Ad ID","Collection candidate","Spend CAD",
                                     "GA4 sessions","Meta purchases","Meta purchase value CAD","Meta CPA CAD","Meta ROAS",
                                     "Shopify orders","Shopify revenue CAD","Shopify cost per order CAD","Shopify ROAS",
                                     "Attribution window","Coverage")})
        outputs[level]=output
    for group,field,ascending in (("Campaigns","Meta purchase value CAD",False),("Ads and creative","Link clicks",False),
            ("Ads and creative","Link CPC CAD",True),("Ads and creative","Link CTR",False),("Ads and creative","Meta ROAS",False),
            ("Ads and creative","Spend CAD",False)):
        candidates=[]
        for entry,r in zip(outputs[group],detail(group)):
            key=next(k for k,v in METRICS.items() if v==field)
            if not r["current_complete"] or key in r["current_partial"] or not present(entry.get(field)):
                continue
            if key=="spend" and (r.get("website_purchases")!=0 or "website_purchases" in r["current_partial"] or not r.get("spend")):
                continue
            if not ascending and not entry[field]:
                continue
            candidates.append(entry)
        summary.extend(ranking("Spend without purchases" if field=="Spend CAD" else ("Lowest " if ascending else "Highest ")+field,
                    candidates,field,lambda e:e[levels[group][0]],ascending))
    day_rows={r["item"]:r for r in sheets["Daily"] if r["item"]!="Total"}
    parts=defaultdict(list)
    for r in sheets.get("Daily placements",[]):
        if scope["platform"]=="All Meta placements" or scope["platform"]==r["platform"]:
            parts[r["day"]].append(r)
    daily=[]
    for day in days(scope):
        key=str(day)
        sample=day_rows.get(key,{})
        delivery=by_day[key]
        aids={r["account_id"] for r in delivery}
        account=next(iter(aids)) if len(aids)==1 else scope.get("account_id")
        breakdown=parts[key]
        # Use a single grain per day. Fall back to the verified total on discrepancies.
        if (not breakdown or sample.get("spend") is None or any(r.get("spend") is None for r in breakdown)
                or abs(sum(r["spend"] for r in breakdown)-sample["spend"])>.005):
            breakdown=[dict(sample,platform=scope["platform"])]
        for part in breakdown:
            status="No verified delivery data" if sample.get("spend") is None else coverage(sample)
            daily.append({"Date":day,"Day":day.strftime("%A"),"Account":account,"Platform":part["platform"],
                          "Day ad types":words(d["ad_type"] for d in delivery),**metrics(part),"Coverage":status})
    for r in accounts:
        notes["Account "+str(r["account_id"])]=f"{r['start']} – {r['end']} · publisher platforms {r.get('placements')}"
    for r in detail("Accounts"):
        if r.get("spend") is not None:
            notes["Spend CAD · "+str(r["account_id"])]=r["spend"]
        notes["Account reach "+str(r["account_id"])]=f"{r['reach']:,} estimated" if r.get("reach") is not None else "Unavailable"
    notes.update({"Coverage":coverage(total),"Attribution settings":words(total.get("current_settings")),
        "Clicks":"All clicks include ad interactions. Link clicks measure link actions. CTR = clicks / impressions. CPC = spend / clicks. Link measures use link clicks. CPM = spend per thousand impressions.",
        "Sales":"Meta website purchases use Meta attribution. Shopify uses last non-direct click with last-visit fallback. Never combine revenue or counts. ROAS = respective revenue / spend. GA4 sessions support traffic analysis.",
        "Conversion scope":"One row per ad for the selected period. Daily conversion evidence is in Daily Performance. Customer records and unsupported transaction joins are excluded.",
        "Promotion":"Use the verified ad type. Unknown classifications remain unclassified. Product labels are inferred from available copy.",
        "Placement":"Publisher platform totals overlap campaign and ad views. All means selected accounts combined. Feed and story settings describe targeting, not measured placement. No invented account splits.",
        "Daily":"One platform breakdown or one total per day. Ad types describe the day. A verified empty day has zero spend. Gaps are unavailable.",
        "Audiences":"Configured targeting is not actual delivery. Reach is estimated, never added across accounts or days. Frequency requires matching reach.",
        "Comparisons":"Prior delivery changes require comparable coverage. Partial or missing purchase evidence is not a confirmed zero."})
    if not any(r.get("Meta purchases") is not None for r in sales):
        notes["Purchase coverage"]="Meta purchases unavailable for individual ads. Missing conversions do not establish zero purchases."
    if sheets.get("Reconciliation"):
        notes["Reconciliation"]=f"{len(sheets['Reconciliation'])} delivery exceptions, including any placement differences or link clicks exceeding all clicks. Reported values retained."
    return {"Executive Summary":summary,"Platform Performance":platforms,"Campaign Performance":outputs["Campaigns"],
            "Ad Set Performance":outputs["Ad sets"],"Ad & Creative Performance":outputs["Ads and creative"],
            "Daily Performance":daily,"Conversions & Sales":sales,
            "Reporting Context":[{"Topic":k,"Explanation":v} for k,v in notes.items()]}
