"""Tenant-scoped, reversible Business Suite observations. No raw file storage."""
import csv
import hashlib
import io
import math
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from uuid import UUID

from psycopg2.extras import Json
from backend.repositories import database
from backend.organic_scope import REPORT_ZONE

# Public Page identifier verified against the Graph post suffixes and Reel permalinks.
PAGE_ALIASES = {"61596020173678": "1448087135051498"}
# Business Suite cover update and Graph substory share image 122118569355534005
# and publication minute 2026-12-09 03:53 UTC. Never generalize by caption/time.
POST_ALIASES = {("1448087135051498","122118569349534005"): "1845299693477967"}


def view_alias(post):
    """Only reviewed substory IDs have a different Page publication for views."""
    return next((f"{page}_{parent}" for (page,parent),child in POST_ALIASES.items()
                 if post == f"{page}_{child}"), None)


def resolve(records, api, lookup):
    for row in records:
        pid = row["post"]
        alias = POST_ALIASES.get((api,pid))
        if pid in lookup or alias in lookup:
            row["item"] = lookup.get(pid) or lookup.get(alias)
        else:
            row.setdefault("item",None)
    mapped = [r["item"] for r in records if r["item"]]
    if len(mapped) != len(set(mapped)):
        raise ValueError("Two export rows refer to the same publication.")
ZONES = ("America/Los_Angeles", "America/Toronto", "UTC")
CREATIVES = ("Product in hand", "Presenter", "Showcase", "Storytelling", "Educational",
             "Lifestyle", "Slideshow", "Price", "Comparison", "Static photo", "Carousel", "Technology")
FIELDS = set("Views|Viewers|Reach|Likes|Comments|Shares|Follows|Saves|Reactions|Total clicks|Link Clicks|Duration (sec)|Reactions, Comments and Shares|Negative feedback from users|Unique negative feedback from users|3-Second viewers|1-minute viewers".split("|"))
RETENTION = re.compile(r"Percentage of (total|15-second) views at interval (\d{1,3})")
VIDEO = re.compile(r"(?:Views|3-second video views|1-minute video views|Seconds viewed|Average Seconds viewed)(?: from (?:Organic posts|Boosted posts|Recommendations|Shares|Followers|Non-followers))?")


def parse(text, zone, observed):
    if zone not in ZONES or observed.tzinfo is None or observed > datetime.now(timezone.utc):
        raise ValueError("Choose a valid export time with timezone.")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    headers = reader.fieldnames or []
    fb = "Page ID" in headers
    if (fb == ("Account ID" in headers) or len(set(headers)) != len(headers)
            or not {"Post ID","Publish time","Date","Views"} <= set(headers)):
        raise ValueError("Expected a Facebook or Instagram lifetime post export.")
    platform = "facebook" if fb else "instagram"
    preset = ("Detailed" if "Views from Organic posts" in headers else "Published") if fb else "Post"
    rows = {}
    account = None
    for r in reader:
        if None in r or None in r.values() or len(rows) >= 2000 or r["Date"].strip().lower() != "lifetime":
            raise ValueError("Choose up to 2,000 complete lifetime rows.")
        acc = r["Page ID" if fb else "Account ID"].strip()
        pid = r["Post ID"].strip()
        if not all(re.fullmatch("[0-9]{1,32}", s) for s in (acc,pid)) or account not in (None,acc) or pid in rows:
            raise ValueError("Invalid or duplicate ID, or mixed accounts.")
        account = acc
        stamp = r["Publish time"].strip()
        for fmt in ("%m/%d/%Y %H:%M","%m/%d/%Y %H:%M:%S","%Y-%m-%d %H:%M","%Y-%m-%d %H:%M:%S","%m/%d/%Y %I:%M %p"):
            try:
                local = datetime.strptime(stamp, fmt).replace(tzinfo=ZoneInfo(zone))
                break
            except ValueError:
                continue
        else:
            raise ValueError("Unsupported publication time.")
        if local > observed or local.utcoffset()!=local.replace(fold=1).utcoffset():
            raise ValueError("Ambiguous publication time or export before publication.")
        values = {}
        for key, raw in r.items():
            if not (key in FIELDS or VIDEO.fullmatch(key) or RETENTION.fullmatch(key)):
                continue
            if raw.strip() in ("", "-", "N/A", "—"):
                continue
            number = float(raw.strip())
            if not math.isfinite(number) or number < 0 or number > 2**53:
                raise ValueError("Invalid measurement.")
            if not ("viewed" in key or "interval" in key or key=="Duration (sec)") and not number.is_integer():
                raise ValueError("Invalid count.")
            values[key] = number
        rows[pid] = dict(post=pid, published=local.isoformat(), values=values)
    if not rows:
        raise ValueError("Empty report.")
    return platform, account, preset, list(rows.values())


def receive(cur, org, text, zone, observed, save=False):
    platform, account, preset, records = parse(text, zone, observed)
    api = PAGE_ALIASES.get(account,account) if platform=="facebook" else account
    cur.execute("""select id,external_id from marketing_content_items
                   where organization_id=%s and source=%s and source_account=%s""",(org,platform,api))
    lookup = {r["external_id"].removeprefix(api+"_"):str(r["id"]) for r in cur.fetchall()}
    resolve(records,api,lookup)
    if not any(r["item"] for r in records):
        raise ValueError("No matching posts for this authorized account.")
    digest = hashlib.sha256(text.lstrip("\ufeff").replace("\r\n","\n").encode()).hexdigest()
    result = dict(platform=platform,account=account,preset=preset,observed=observed,zone=zone,
                  basis="Lifetime", matched=sum(bool(r["item"]) for r in records),rows=records)
    if save:
        cur.execute("""insert into marketing_suite_batches
            (organization_id,digest,platform,account,preset,observed,zone,records)
            values (%s,%s,%s,%s,%s,%s,%s,%s)
            on conflict (organization_id,digest) do nothing returning batch""",
            (org,digest,platform,account,preset,observed,zone,Json(records)))
        result["status"] = "Imported" if cur.fetchone() else "Already registered"
    return result


def manage(org, action, payload):
    with database() as cur:
        if action in ("preview","import"):
            text = payload["text"]
            if not isinstance(text,str) or len(text)>4000000:
                raise ValueError()
            return receive(cur,org,text,payload["zone"],datetime.fromisoformat(payload["observed"]),action=="import")
        if action in ("reverse","restore"):
            cur.execute("""update marketing_suite_batches set reversed=case when %s then now() end
                where organization_id=%s and batch=%s""",(action=="reverse",org,str(UUID(payload["batch"]))))
        elif action=="label":
            label = payload["collection"].strip()
            creative = payload["creative"]
            if creative not in ("",*CREATIVES) or not re.fullmatch(r"[\w .-]{0,60}",label):
                raise ValueError()
            cur.execute("""insert into marketing_creative_labels
                select organization_id,id,%s,%s from marketing_content_items
                where organization_id=%s and id=%s and source in ('facebook','instagram')
                on conflict(organization_id,item_id) do update set collection=excluded.collection, creative=excluded.creative""",
                (label,creative,org,str(UUID(payload["item"]))))
        else:
            raise ValueError()
        return {"updated":cur.rowcount}


def load(org):
    with database() as cur:
        cur.execute("""select batch,platform,account,preset,observed,zone,imported,reversed,records
                       from marketing_suite_batches where organization_id=%s order by observed desc,imported desc""",(org,))
        batches = cur.fetchall()
        # Resolve late discoveries on read, retaining the original imported evidence.
        cur.execute("""select source,source_account,external_id,id from marketing_content_items
                       where organization_id=%s and source in ('facebook','instagram')""",(org,))
        lookups = {}
        for r in cur.fetchall():
            api = r["source_account"]
            lookups.setdefault((r["source"],api),{})[r["external_id"].removeprefix(api+"_")] = str(r["id"])
        for b in batches:
            api = PAGE_ALIASES.get(b["account"],b["account"]) if b["platform"]=="facebook" else b["account"]
            resolve(b["records"],api,lookups.get((b["platform"],api),{}))
        cur.execute("select * from marketing_creative_labels where organization_id=%s",(org,))
        return batches,{str(r["item_id"]):r for r in cur.fetchall()}

def promotions(org, end):
    """Positive delivery is historical evidence. An ACTIVE flag alone is insufficient."""
    from backend import meta_accounts as policy
    from collections import defaultdict
    result=defaultdict(list)
    with database() as cur:
        cur.execute("""select r.account_id,r.resource_id,r.data,d.day,d.data as delivery
            from marketing_meta_ads_resources r join marketing_meta_ads_daily d
            on r.organization_id=d.organization_id and r.account_id=d.account_id and r.resource_id=d.ad_id
            where r.organization_id=%s and r.kind='ads' and r.account_id=any(%s) and d.day<=%s
            order by d.day""",(org,list(policy.ACCOUNTS),end))
        for row in cur.fetchall():
            account,ad,delivery=row["account_id"],row["data"],row["delivery"]
            if not policy.allowed(account,ad,"ads") or not policy.allowed(account,delivery):
                continue
            if not (float(delivery.get("spend") or 0)>0 or float(delivery.get("impressions") or 0)>0):
                continue
            creative=ad.get("creative") or {}
            explicit=ad.get("boosted_post_id")
            post=explicit or creative.get("source_instagram_media_id") or creative.get("object_story_id")
            if not post:
                continue
            boost=bool(explicit or ad.get("is_boosted_post") is True or
                       (account==policy.SECONDARY and row["resource_id"]==policy.INSTAGRAM_BOOST))
            result[str(post)].append((row["day"],boost))
    return result
