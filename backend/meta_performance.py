"""Daily delivery facts plus separately scoped account reach."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from math import fsum
from decimal import Decimal
from typing import Literal
from urllib.parse import parse_qs

from pydantic import BaseModel, Field

from backend import meta_ads, meta_accounts as policy
from backend.metrics import previous_period, ratio
from backend.order_attribution import classify
from backend.organic_scope import REPORT_ZONE, measurement
from backend.repositories import database

TYPES = ("Conventional ads", "Boosted posts", "Unclassified ads")
LEVELS = ("Platforms", "Campaigns", "Ad sets", "Ads and creative", "Ad types", "Creative formats", "Accounts")
KEYS = dict(zip(LEVELS, ("publisher_platform", "campaign_id", "adset_id", "ad_id", "kind", "creative_format", "account_id")))
ACTIONS = {
    "messaging": "onsite_conversion.messaging_conversation_started_7d",
    "landing": "landing_page_view", "reactions": "post_reaction", "comments": "comment",
    "shares": "post", "saves": "onsite_conversion.post_save", "engagement": "post_engagement",
    "profile": "profile_visit", "leads": "lead", "registrations": "offsite_conversion.fb_pixel_complete_registration",
    "carts": "offsite_conversion.fb_pixel_add_to_cart", "checkouts": "offsite_conversion.fb_pixel_initiate_checkout",
    "video": "video_view", "product_views": "offsite_conversion.fb_pixel_view_content",
}
BASE = ("spend", "impressions", "clicks", "inline_link_clicks", "website_purchases", "website_purchase_value")
RATES = {
    "cpm": ("spend", "impressions"), "ctr": ("clicks", "impressions"),
    "link_ctr": ("inline_link_clicks", "impressions"), "cpc": ("spend", "clicks"),
    "link_cpc": ("spend", "inline_link_clicks"), "meta_cpa": ("spend", "website_purchases"),
    "meta_roas": ("website_purchase_value", "spend"), "shop_cpa": ("spend", "orders"),
    "shop_roas": ("sales", "spend"), "engagement_rate": ("engagement", "impressions"),
    "cpe": ("spend", "engagement"), "cpl": ("spend", "leads"),
}
EXTERNAL = ("enquiries", "qualified_leads", "orders", "sales", "visits", "new_customers", "newsletter", "gross_margin")
METRICS = (*BASE, "reach", "frequency", *ACTIONS, *EXTERNAL, *RATES)


class Filters(BaseModel):
    start: date | None = None
    end: date
    account_id: Literal["", policy.PRIMARY, policy.SECONDARY] = ""
    platform: str = Field(default="", max_length=80)
    adsets: list[str] = Field(default_factory=list, max_length=1000)
    ads: list[str] = Field(default_factory=list, max_length=1000)
    campaigns: list[str] = Field(default_factory=list, max_length=1000)
    kind: Literal["", "Conventional ads", "Boosted posts", "Unclassified ads"] = ""


def creative_info(ad, published):
    creative = ad.get("creative") or {}
    ids = [str(creative[k]) for k in ("object_story_id", "effective_object_story_id",
           "source_instagram_media_id", "effective_instagram_media_id") if creative.get(k)]
    original = next((key for key in ids if key in published), None)
    spec = creative.get("object_story_spec") or {}
    assets = creative.get("asset_feed_spec") or {}
    if ad.get("is_boosted_post") is True or ad.get("boosted_post_id"):
        kind, reason = TYPES[1], "Explicit promotion metadata"
        original = original or ad.get("boosted_post_id")
    elif original or creative.get("object_story_id") or creative.get("source_instagram_media_id"):
        kind, reason = TYPES[2], "Existing post association alone cannot prove a boost"
    elif any(spec.get(k) for k in ("link_data", "video_data", "photo_data", "template_data")) or (
            assets.get("bodies") and (assets.get("images") or assets.get("videos"))):
        kind, reason = TYPES[0], "Ad-built story or dynamic creative assets"
    else:
        kind, reason = TYPES[2], "Insufficient promotion evidence"
    format_name = ("Carousel" if (spec.get("link_data") or {}).get("child_attachments") else
                   "Dynamic" if assets else "Video" if spec.get("video_data") or creative.get("video_id") else
                   "Image" if spec.get("photo_data") or creative.get("image_hash") else
                   "Link" if spec.get("link_data") else "Unknown")
    return dict(kind=kind, creative_format=format_name, basis=reason, content_id=original, story_ids=ids)


def classify_promotion(ad, campaign, info):
    """Campaign association needs a matching source. A reused story alone is ambiguous."""
    creative = ad.get("creative") or {}
    target = str(campaign.get("boosted_object_id") or "")
    source = str(creative.get("source_instagram_media_id") or "")
    if target and target != "0":
        matches = [key for key in info["story_ids"] if key == target or key.endswith("_"+target)]
        if matches:
            info.update(kind=TYPES[1], basis="Campaign boosted_object_id matches creative reference",
                        content_id=matches[0])
        else:
            info.update(kind=TYPES[2], basis="Campaign boost target does not match creative")
    elif ad.get("account_id") == policy.SECONDARY and ad.get("id") == policy.INSTAGRAM_BOOST:
        if policy.allowed(policy.SECONDARY, ad, "ads") and source == policy.REVIEWED_INSTAGRAM_SOURCE:
            info.update(kind=TYPES[1], basis="Reviewed promotion and original Instagram media match",
                        content_id=source)
        else:
            info.update(kind=TYPES[2], basis="Reviewed promotion evidence changed or missing")


def normalize(row, info):
    result = {**row, **info}
    actions = defaultdict(list)
    for entry in row.get("actions") or []:
        try:
            value = float(entry["value"])
        except (KeyError, TypeError, ValueError):
            continue
        if measurement(value):
            actions[entry["action_type"]].append(value)
    for name, action in ACTIONS.items():
        values = actions[action]
        result[name] = values[0] if len(values) == 1 else None
    if measurement(row.get("landing_page_views")):
        result["landing"] = row["landing_page_views"]
    return result


def aggregate(rows, complete, outcomes=(), external_ok=None, *, covered_rows=False):
    """Positive subtotals are useful. Missing observations cannot establish zero or a ratio."""
    values, partial, counts = {}, [], {}
    settings = sorted({r.get("attribution_setting") or "Unknown" for r in rows})
    for key in (*BASE, *ACTIONS):
        valid = [r[key] for r in rows if measurement(r.get(key))]
        counts[key] = len(valid)
        subtotal = fsum(valid) if valid else None
        if key == "spend" and valid:
            subtotal = float(sum(Decimal(str(v)) for v in valid))
        if valid and (len(valid) != len(rows) or not complete):
            partial.append(key)
            if not subtotal:
                subtotal = None
        if key in ("website_purchases", "website_purchase_value") and len(settings) > 1:
            subtotal = None
        values[key] = subtotal
    values.update(reach=None, frequency=None)
    if complete and len(rows)==1 and measurement(rows[0].get("reach")):
        values["reach"] = rows[0]["reach"]
        values["frequency"] = ratio(values["impressions"],values["reach"])
    for key in EXTERNAL:
        valid = [r[key] for r in outcomes if measurement(r.get(key))]
        values[key] = fsum(valid) if valid else None
        if key in ("orders", "sales") and (external_ok or {}).get(key) and not any("orders" in r for r in outcomes):
            values[key] = 0
        if valid and (not (external_ok or {}).get(key) or
                      (key == "sales" and len(valid) != sum("orders" in r for r in outcomes))):
            partial.append(key)
            if not values[key]:
                values[key] = None
    for key, (num, den) in RATES.items():
        value = ratio(values[num], values[den]) if num not in partial and den not in partial else None
        # A pending trailing day need not suppress ratios of fully paired delivery rows.
        if (not complete and covered_rows and rows and key in ("ctr","link_ctr","cpc","link_cpc","cpm")
                and counts[num]==counts[den]==len(rows)):
            value = ratio(fsum(r[num] for r in rows),fsum(r[den] for r in rows))
            if value is not None:
                partial.append(key)
        values[key] = value * 1000 if key == "cpm" and value is not None else value
    return dict(values=values, partial=partial, reported=counts, rows=len(rows), settings=settings,
                days=len({r["day"] for r in rows}), complete=complete,
                objectives=sorted({r["objective"] for r in rows}), types=sorted({r["kind"] for r in rows}))


def tag_index(ads):
    index = defaultdict(set)
    for ad in ads:
        if ad.get("campaign_id"):
            index[ad["campaign_id"], ad["id"]].add(ad["id"])
            index[ad["campaign_id"], ""].add(ad["id"])
        tags = parse_qs((ad.get("creative") or {}).get("url_tags") or "")
        for campaign in tags.get("utm_campaign", []):
            index[campaign, ""].add(ad["id"])
            for content in tags.get("utm_content", []):
                index[campaign, content].add(ad["id"])
    return index


def identify(tags, ads, index):
    """Only propagate a dimension shared by all possible matches. Tags can be reused."""
    campaign, content = tags.get("campaign"), tags.get("content")
    ids = index.get((campaign, content or ""), set())
    term = tags.get("term")
    if term and term in ads:
        ids = ids & {term}
    elif term and any(a.get("adset_id") == term for a in ads.values()):
        ids = {i for i in ids if ads[i].get("adset_id") == term}
    matches = [ads[i] for i in ids]
    result = {}
    for field, name in (("account_id", "account_id"), ("id", "ad_id"), ("adset_id", "adset_id"), ("campaign_id", "campaign_id"), ("kind", "kind"), ("creative_format", "creative_format")):
        options = {m.get(field) for m in matches}
        if len(options) == 1 and None not in options:
            result[name] = options.pop()
    return result


def fetch_sources(org, first, end):
    """Read only measurement fields. Never expose journey records, order IDs or UTMs to the UI."""
    with database() as cur:
        cur.execute("set transaction isolation level repeatable read, read only")
        cur.execute("select external_id from marketing_content_items where organization_id=%s and source in ('facebook','instagram')", (org,))
        published = {r["external_id"] for r in cur.fetchall()}
        cur.execute("""select * from marketing_commerce_coverage where organization_id=%s
                       and source in ('shopify_orders','ga4_store')""", (org,))
        sources = defaultdict(list)
        for r in cur.fetchall():
            sources[r["source"]].append(r)
        coverage, events = {}, []
        for source, configs in sources.items():
            if len(configs) != 1:
                continue
            config = configs[0]
            if config["timezone"] not in ("America/Toronto", "America/New_York"):
                continue
            coverage[source] = config
            if source == "shopify_orders":
                cur.execute("""select (created_at at time zone 'America/Toronto')::date as day,
                    amount, currency, utm, report, journey, to_jsonb(o)->'evaluation' as evaluation
                    from marketing_shopify_orders o
                    left join marketing_order_attribution using (organization_id,shop,order_id)
                    where organization_id=%s and shop=%s and eligible
                    and (created_at at time zone 'America/Toronto')::date between %s and %s""",
                    (org, config["account"], first, end))
                orders = cur.fetchall()
                variants = {}
                cur.execute("select to_regclass('public.marketing_evaluation_snapshots') as available")
                if cur.fetchone()["available"]:
                    cur.execute("""select data from marketing_evaluation_snapshots where organization_id=%s
                                   and account=%s and source='shopify_products'""", (org, config["account"]))
                    variants = {v["id"]: v for r in cur.fetchall() for v in r["data"].get("variants", [])}
                for order in orders:
                    report, journey = order["report"] or {}, order["journey"] or {}
                    utm = (journey.get("lastVisit") or {}).get("utmParameters") or order["utm"] or {}
                    platform, traffic = classify(report, journey, utm)
                    if traffic in ("Unknown","Unspecified"):
                        events.append(dict(day=str(order["day"]), tags={}, unresolved_order=True))
                    if traffic != "Paid" or platform not in ("Instagram", "Facebook", "Meta Ads", "Meta"):
                        continue
                    # Never borrow a different visit's creative when Shopify supplies attribution.
                    tags = {k: report.get("utm_"+k) if report else utm.get(k) for k in ("campaign","content","term")}
                    events.append(dict(day=str(order["day"]), publisher_platform=platform.lower(), tags=tags,
                                       orders=1, sales=float(order["amount"]) if order["currency"] == "CAD" else None,
                                       gross_margin=margin(order, variants)))
            else:
                cur.execute("""select day,source,campaign,sum((metrics->>'sessions')::numeric) as sessions
                    from marketing_ga4_store_daily where organization_id=%s and property_id=%s
                    and day between %s and %s and lower(source) in ('facebook','instagram','meta','fb','ig')
                    and lower(medium) in ('paid_social','paid','cpc','ppc')
                    group by day,source,campaign""", (org, config["account"], first, end))
                for r in cur.fetchall():
                    if measurement(r["sessions"]):
                        events.append(dict(day=str(r["day"]), tags={"campaign":r["campaign"]}, visits=float(r["sessions"])))
        cur.execute("select to_regclass('public.marketing_organic_enquiries') as present")
        if not cur.fetchone()["present"]:
            return published, coverage, events
        cur.execute("""select enquiry_date,platform,to_jsonb(e)->>'paid_ad_id' as ad,
                       to_jsonb(e)->>'paid_campaign_id' as campaign from marketing_organic_enquiries e
                       where organization_id=%s and enquiry_date between %s and %s and not is_test
                       and to_jsonb(e)->>'traffic_source'='Paid' order by enquiry_date,platform,ad""",(org,first,end))
        for r in cur.fetchall():
            events.append(dict(day=str(r["enquiry_date"]),publisher_platform=r["platform"],enquiries=1,
                               tags={"campaign":r["campaign"],"content":r["ad"]}))
        return published, coverage, events


def margin(order, variants):
    detail = order.get("evaluation") or {}
    lines = detail.get("line_items") or {}
    tax = detail.get("tax") or {}
    if not lines.get("nodes") or lines.get("pageInfo", {}).get("hasNextPage", True) or tax.get("currencyCode") != "CAD" or order["currency"] != "CAD":
        return None
    costs = []
    for item in lines["nodes"]:
        variant = variants.get((item.get("variant") or {}).get("id"), {})
        cost = (variant.get("inventoryItem") or {}).get("unitCost") or {}
        if cost.get("currencyCode") != "CAD" or not cost.get("amount"):
            return None
        costs.append(float(cost["amount"]) * item["currentQuantity"])
    return float(order["amount"]) - float(tax["amount"]) - fsum(costs)


def matches(row, filters):
    return (not filters.account_id or row.get("account_id") == filters.account_id) and (not filters.campaigns or row.get("campaign_id") in filters.campaigns) and (
        not filters.kind or row.get("kind") == filters.kind) and (
        not filters.ads or row.get("ad_id") in filters.ads) and (
        not filters.adsets or row.get("adset_id") in filters.adsets)


def group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        if row.get(key):
            groups[row[key]].append(row)
    return groups


def period(data, sources, filters, start, end):
    first, last = str(start), str(end)
    account = data["account"]
    state = data.get("platform_status") or {}
    complete = not data.get("missing_accounts") and str(account["synced_from"]) <= first <= last <= str(account["synced_through"])
    split_ok = bool(state.get("state") != "unavailable" and state.get("start") and state.get("end") and state["start"] <= first <= last <= state["end"])
    events, coverage = sources
    unresolved = any(r.get("unresolved_order") and first <= r["day"] <= last for r in events)
    in_period = [r for r in events if first <= r["day"] <= last and not r.get("unresolved_order")]
    outcomes = [r for r in in_period if matches(r, filters) and (
        not filters.platform or filters.platform == r.get("publisher_platform"))]
    scoped = {}
    for key, source in (("orders", "shopify_orders"), ("sales", "shopify_orders"), ("visits", "ga4_store")):
        c = coverage.get(source)
        scoped[key] = bool(c and c["start_day"] <= start <= end <= c["end_day"] and
                           (source != "shopify_orders" or not unresolved and
                            (not filters.platform or all(r.get("publisher_platform") in ("facebook","instagram")
                                                         for r in in_period if "orders" in r))) and
                           all(matches(e, filters) or (not filters.campaigns or e.get("campaign_id"))
                               and (not filters.ads or e.get("ad_id")) and (not filters.adsets or e.get("adset_id"))
                               and (not filters.account_id or e.get("account_id")) and (not filters.kind or e.get("kind")) for e in in_period if key in e))

    def select(field):
        return [r for r in data[field] if first <= r["day"] <= last and matches(r, filters)
                and (not filters.platform or field == "daily" or r["publisher_platform"] == filters.platform)]

    parts = select("platform_daily")
    rows = parts if filters.platform else select("daily")
    if filters.platform:
        complete = complete and split_ok
    levels = {}
    for level, key in {**KEYS, "Total": None, "Daily": "day"}.items():
        delivery = parts if level == "Platforms" else rows
        by_key = group(delivery, key) if key else {"Total": rows}
        evidence = group(outcomes, key) if key else {"Total": outcomes}
        totals = {}
        for identifier in sorted(by_key.keys() | evidence.keys()):
            entries = by_key.get(identifier, [])
            linked = evidence.get(identifier, [])
            if level == "Platforms" and not entries and identifier not in ("facebook", "instagram"):
                continue
            ok = complete and (level != "Platforms" or split_ok)
            if level == "Accounts":
                source = next((a for a in data.get("accounts", []) if a["account_id"] == identifier), None)
                if source:
                    ok = str(source["synced_from"]) <= first <= last <= str(source["synced_through"])
                    if filters.platform:
                        placement = source["data"].get("publisher_platform", {})
                        ok = ok and placement.get("state") == "available" and placement.get("start","") <= first <= last <= placement.get("end","")
            ext = {k: valid and (not key or all(r.get(key) for r in outcomes if k in r))
                   for k, valid in scoped.items()}
            if level == "Platforms":
                ext["visits"] = False
                if any(r.get(key) not in ("facebook","instagram") for r in outcomes if "orders" in r):
                    ext["orders"] = ext["sales"] = False
            cutoff = str(account["synced_through"])
            trusted = (not data.get("missing_accounts") and str(account["synced_from"])<=first
                       and all(a.get("spend_verified") for a in data.get("accounts",[])))
            if filters.platform or level=="Platforms":
                trusted = trusted and state.get("state")=="available" and bool(state.get("start")) and state["start"]<=first
                cutoff = min(cutoff,state.get("end") or "")
            covered = trusted and first<=cutoff<last and all(r["day"]<=cutoff for r in entries)
            totals[identifier] = aggregate(entries, ok, linked, ext, covered_rows=covered)
            if ((level != "Daily" and first != last) or
                    (not filters.account_id and level in ("Total","Daily","Platforms","Ad types","Creative formats"))):
                totals[identifier]["values"].update(reach=None,frequency=None)
        levels[level] = totals
    # Only an empty delivery day can imply zero. A filter miss or a missing
    # spend field on an actual ad is not evidence of no delivery.
    accounts = {a["account_id"]: a for a in data.get("accounts", [])}
    wanted = policy.selected(filters.account_id)
    if not (filters.ads or filters.adsets or filters.campaigns or filters.kind or data.get("missing_accounts")):
        occupied = {(r["account_id"], r["day"]) for source in ("daily", "platform_daily")
                    for r in data.get(source, []) if r.get("account_id")}
        def no_delivery(group, key, account=False):
            sample = group.setdefault(key, aggregate([], True))
            sample["values"].update(spend=0.0, impressions=0, clicks=0, inline_link_clicks=0)
            if account or filters.account_id:
                sample["values"]["reach"] = 0

        empty_days = {}
        dates = {str(start + timedelta(days=i)) for i in range((end-start).days+1)}
        for aid in wanted:
            a = accounts.get(aid)
            if not a or not a.get("spend_verified"):
                continue
            empty_days[aid] = {d for d in dates if str(a["synced_from"]) <= d <= str(a["synced_through"])
                               and (aid, d) not in occupied and (not filters.platform or
                               state.get("state") == "available" and state["start"] <= d <= state["end"])}
            if empty_days[aid] == dates:
                no_delivery(levels["Accounts"],aid,True)
        if len(empty_days) == len(wanted):
            shared = set.intersection(*empty_days.values())
            for d in shared:
                no_delivery(levels["Daily"],d)
            if shared == dates and not rows:
                no_delivery(levels["Total"],"Total")
    return levels, parts, rows


def change(current, previous):
    absolute, percent = {}, {}
    for k in METRICS:
        a, b = current["values"][k], previous["values"][k]
        if (a is None or b is None or k in current["partial"] or k in previous["partial"]
                or not current["complete"] or not previous["complete"] or
                (k in ("website_purchases", "website_purchase_value", "meta_cpa", "meta_roas") and
                 current["settings"] != previous["settings"])):
            continue
        absolute[k] = a-b
        percent[k] = ratio(a-b, b)
    return absolute, percent


def build(data, sources, filters, start):
    end = filters.end
    before, until = previous_period(start, end)
    account = data["account"]
    campaigns = {r["id"]: r for r in data["campaigns"]}
    sets = {r["id"]: r for r in data["adsets"]}
    published, coverage, events = sources
    ads = {}
    for ad in data["ads"]:
        campaign = campaigns.get(ad.get("campaign_id"), {})
        info = creative_info(ad, published)
        classify_promotion(ad, campaign, info)
        ads[ad["id"]] = {**ad, **info}
    # Resolve tags across both accounts before filtering, so shared UTMs stay ambiguous.
    universe = {a["id"]:a for a in data.get("attribution_ads", [])}
    universe.update(ads)
    tags = tag_index(universe.values())
    events = [{**identify(r["tags"], universe, tags), **{k:v for k,v in r.items() if k != "tags"}} for r in events]
    prepared = dict(data)
    for field in ("daily", "platform_daily"):
        prepared[field] = []
        seen = set()
        for row in data.get(field, []):
            key = (row.get("account_id"), row["day"], row["ad_id"], row.get("publisher_platform"))
            if key in seen:
                raise ValueError("Duplicate delivery grain in saved Meta data.")
            seen.add(key)
            ad = ads.get(row["ad_id"], {})
            info = dict(creative_format=ad.get("creative_format","Unknown"), kind=ad.get("kind", TYPES[2]),
                        objective=campaigns.get(row["campaign_id"], {}).get("objective") or "Unknown")
            prepared[field].append(normalize(row, info))
    current, parts, rows = period(prepared, (events, coverage), filters, start, end)
    if filters.start is None:
        previous = {level:{} for level in current}
    else:
        previous, _, _ = period(prepared, (events, coverage), filters, before, until)
    lookup = {"Campaigns": campaigns, "Ad sets": sets, "Ads and creative": ads}
    levels = {}
    empty = aggregate([], False)
    for level, groups in current.items():
        records = []
        identifiers = groups.keys() | previous[level].keys()
        if level == "Daily":
            identifiers = set(groups) | {str(start + (date.fromisoformat(k) - before)) for k in previous[level]}
        for key in sorted(identifiers):
            now = groups.get(key, empty)
            prior_key = key
            if level == "Daily":
                if not str(start) <= key <= str(end):
                    continue
                prior_key = str(before + (date.fromisoformat(key)-start))
            prior = previous[level].get(prior_key, empty)
            delta, pct = change(now, prior)
            item = lookup.get(level, {}).get(key, {})
            label = item.get("name") or (key.replace("_"," ").title() if level == "Platforms" else key)
            if level == "Accounts":
                label = policy.LABELS.get(key, key)
            records.append(dict(id=key, label=label, account_id=key if level=="Accounts" else item.get("account_id"), current=now, previous=prior, absolute=delta, percent=pct,
                                campaign_id=key if level == "Campaigns" else item.get("campaign_id"),
                                adset_id=key if level == "Ad sets" else item.get("adset_id"),
                                ad_id=key if level == "Ads and creative" else None,
                                status=item.get("effective_status") or item.get("status"),
                                content_id=item.get("content_id"), basis=item.get("basis")))
        levels[level] = records
    active = {r["campaign_id"] for r in rows}
    if not filters.platform and not filters.ads and not filters.adsets:
        active.update(c["id"] for c in campaigns.values() if (not filters.campaigns or c["id"] in filters.campaigns)
                      and not filters.kind and str(c.get("start_time") or "")[:10] <= str(end)
                      and (not c.get("stop_time") or c["stop_time"][:10] >= str(start)))
    metadata = {"Campaigns": [c for cid,c in campaigns.items() if cid in active],
                "Ad sets": [s for k,s in sets.items() if k in current["Ad sets"]],
                "Ads and creative": [a for k,a in ads.items() if k in current["Ads and creative"]]}
    all_parts = [r for r in prepared["platform_daily"] if str(start) <= r["day"] <= str(end)]
    options = sorted({r["publisher_platform"] for r in all_parts} | {"facebook","instagram"})
    daily = []
    for name, deliveries in group(parts, "publisher_platform").items():
        days = group(deliveries, "day")
        for day, entries in sorted(days.items()):
            values = aggregate(entries, True)["values"]
            if not filters.account_id:
                values.update(reach=None,frequency=None)
            daily.append(dict(day=day, platform=name, **values))
    flagged = [dict(account_id=r.get("account_id"), day=r["day"], ad_id=r["ad_id"], platform=r["publisher_platform"],
                    clicks=r["clicks"], inline_link_clicks=r["inline_link_clicks"])
               for r in parts if measurement(r.get("clicks")) and measurement(r.get("inline_link_clicks"))
               and r["inline_link_clicks"] > r["clicks"]]
    from backend.meta_platforms import reconcile
    # Compare like-for-like ad days before selecting one publisher.
    unsplit = [r for r in prepared["daily"] if str(start)<=r["day"]<=str(end) and matches(r,filters)]
    issues = reconcile(unsplit, [r for r in all_parts if matches(r,filters)])
    scope = dict(start=str(start), end=str(end), previous_start=str(before) if filters.start else None, previous_end=str(until) if filters.start else None,
                 ad_filter=sorted(filters.ads), adset_filter=sorted(filters.adsets),
                 reporting_basis="Delivery dates" if filters.start else "Lifetime delivery through "+str(end),
                 timezone="America/Toronto", currency=account["data"]["currency"], account_id=account["account_id"],
                 platform=filters.platform or "All Meta placements", campaign_filter=sorted(filters.campaigns),
                 ad_type=filters.kind or "All paid ads", synced_at=str(account["synced_at"]))
    through = str(account["synced_through"])
    split = data.get("platform_status") or {}
    if filters.platform:
        through = min(through,split.get("end") or "") if split.get("state")=="available" else ""
    scope["delivery_through"] = min(str(end),through) if through>=str(start) and not data.get("missing_accounts") else None
    scope["delivery_rate_basis"] = "Paired delivery totals. Partial rates exclude unsynchronized trailing dates."
    account_dates = [dict(account_id=a["account_id"], start=str(a["synced_from"]),
                          end=str(a["synced_through"]), synced_at=str(a["synced_at"]),
                          placements=a["data"].get("publisher_platform",{}).get("state"))
                     for a in data.get("accounts", [])]
    detail = [dict(account_id=r.get("account_id"), day=r["day"], ad_id=r["ad_id"],
                   campaign_id=r["campaign_id"], adset_id=r.get("adset_id"),
                   platform=r.get("publisher_platform") or "All placements", ad_type=r["kind"],
                   classification_basis=ads.get(r["ad_id"], {}).get("basis","Missing ad metadata"),
                   original_content_id=ads.get(r["ad_id"], {}).get("content_id"),
                   **{k:r.get(k) for k in (*BASE,*ACTIONS)}) for r in rows]
    # Disclose potential additional boosts even while filtering to verified boosts.
    universe_filters = filters.model_copy(update={"kind": ""})
    uncertain = [r for r in (prepared["platform_daily"] if filters.platform else prepared["daily"])
                 if str(start) <= r["day"] <= str(end) and matches(r, universe_filters)
                 and (not filters.platform or filters.platform == r["publisher_platform"])
                 and r["kind"] == TYPES[2]]
    if uncertain:
        amounts = [Decimal(str(r["spend"])) for r in uncertain if measurement(r.get("spend"))]
        scope["unclassified_spend_cad"] = float(sum(amounts)) if amounts else None
        scope["classification_note"] = "Unclassified delivery before ad type filtering. Verified boost spend may be incomplete."
    payload = dict(scope=scope, delivery=detail, accounts=account_dates, missing_accounts=data.get("missing_accounts", []), levels=levels, metadata=metadata, platforms=options,
                   campaigns=[dict(id=c["id"], account_id=c.get("account_id"), name=c.get("name"), status=c.get("effective_status") or c.get("status"))
                              for c in campaigns.values()], daily=daily, flagged=flagged, issues=issues,
                   external={k:[str(v["start_day"]),str(v["end_day"])] for k,v in coverage.items()})
    payload["version"] = sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return payload


def report(org, filters):
    if filters.end >= datetime.now(REPORT_ZONE).date() or filters.start and filters.start > filters.end:
        raise ValueError("Select completed Toronto dates in chronological order.")
    start = filters.start
    if not start:
        with database() as cur:
            cur.execute("""select least(min(synced_from),min(day)) as first from marketing_meta_ads_accounts
                          left join marketing_meta_ads_daily using(organization_id,account_id)
                          where organization_id=%s and account_id=any(%s)""", (org,list(policy.selected(filters.account_id))))
            start = cur.fetchone()["first"] or filters.end
    if start < date(2000, 1, 1) or start > filters.end:
        raise ValueError("Select dates within the available reporting history.")
    first = previous_period(start, filters.end)[0] if filters.start else start
    data = meta_ads.report(org, first, filters.end, filters.account_id)
    if not data["account"]:
        raise ValueError("No stored Meta import.")
    if any(a["data"].get("timezone_name") not in ("America/Toronto", "America/New_York", "Canada/Eastern") for a in data.get("accounts",[data["account"]])):
        raise ValueError("Account-day totals cannot be safely rebucketed to Toronto dates.")
    if any(a["data"].get("currency") != "CAD" for a in data.get("accounts",[data["account"]])):
        raise ValueError("This report requires a CAD ad account.")
    from backend.reporting import linked_posts
    result = build(data, fetch_sources(org, first, filters.end), filters, start)
    from backend.meta_reach import attach
    attach(result, org, filters)
    from psycopg2 import Error
    try:
        result["linked"] = linked_posts(org,result)
    except Error:
        result["linked"] = []
        result["link_error"] = "Original post measurements unavailable"
    result["version"] = sha256(json.dumps(result,sort_keys=True,default=str).encode()).hexdigest()
    return result
