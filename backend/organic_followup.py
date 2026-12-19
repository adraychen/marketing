"""Tenant-scoped extensions to the imported content catalog. No customer messaging."""
from collections import Counter
from datetime import date, datetime
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg2.errors import UniqueViolation
from fastapi import Depends, HTTPException

from backend.channels import FIELDS, owned_tags
from backend.organic_links import product_link
from backend.organic_scope import REPORT_ZONE, local_day
from backend.repositories import database

EVIDENCE = ("Unknown or profile DM", "Confirmed unpaid conversation", "Verified organic post referral",
            "Paid or conflicting evidence")
VERIFIED = set(EVIDENCE[1:3])
STATUSES = ("New", "Replied", "Considering", "Purchased", "Closed")


class ProductLink(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    item_id: UUID
    destination: str = Field(max_length=1800)
    campaign: str = Field(default="", max_length=64)


class Enquiry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    platform: Literal["facebook", "instagram"]
    conversation: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$")
    enquiry_date: date
    item_id: UUID | None = None
    model: str = Field(min_length=1, max_length=150)
    category: str = Field(min_length=1, max_length=80)
    discount_code: str | None = Field(default=None, max_length=100)
    content_tag: str | None = Field(default=None, max_length=120)
    status: str
    order_reference: str | None = Field(default=None, max_length=120)
    evidence: str
    is_test: bool = False
    genuine: Literal[True]

    @model_validator(mode="after")
    def validate_enquiry(self):
        if self.status not in STATUSES or self.evidence not in EVIDENCE:
            raise ValueError("Choose a status and attribution evidence.")
        if self.enquiry_date > datetime.now(REPORT_ZONE).date():
            raise ValueError("Choose an enquiry date no later than today.")
        if self.evidence == EVIDENCE[2] and not self.item_id:
            raise ValueError("A verified post referral requires a post.")
        if self.order_reference and self.status != "Purchased":
            raise ValueError("An order reference requires Purchased status.")
        return self


class MarketingContact(BaseModel):
    platform: Literal["facebook","instagram"]
    traffic_source: Literal["Paid","Organic","Direct","Unknown"]
    category: Literal["Comment","Private message","Manual"]
    conversation: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    enquiry_date: date
    model: str = Field(min_length=1,max_length=150)
    genuine: Literal[True]
    ad: str | None = None


def link_tags(url):
    parsed = parse_qs(urlsplit(url).query, keep_blank_values=True)
    return tuple(parsed["utm_" + k][0] for k in FIELDS)


def saved_links(cur, org):
    cur.execute("select to_regclass('public.marketing_organic_links') as present")
    if not cur.fetchone()["present"]:
        return []
    cur.execute("""select item_id,content_tag,url,campaign,created_at from marketing_organic_links
                   where organization_id=%s order by created_at desc""", (org,))
    return [{**r, "tags": link_tags(r["url"])} for r in cur.fetchall()]


def register(org, draft):
    from backend.commerce import ad_destinations
    with database() as cur:
        cur.execute("""select id,external_id,source,published_at,data from marketing_content_items
                       where organization_id=%s and source in ('facebook','instagram','shopify')""", (org,))
        items = cur.fetchall()
        item = next((r for r in items if str(r["id"]) == str(draft.item_id)), None)
        if not item or item["source"] not in ("facebook", "instagram"):
            raise HTTPException(404, "Choose a published post in this organization.")
        try:
            url = product_link(draft.destination, item["source"].title(), draft.item_id, draft.campaign)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        item["registered"] = [url]
        key = link_tags(url)
        if key not in owned_tags(items, ad_destinations(cur, org)):
            raise HTTPException(409, "Ambiguous or paid tracking. Choose a separate organic campaign.")
        cur.execute("""insert into marketing_organic_links(organization_id,item_id,content_tag,campaign,url)
                       values (%s,%s,%s,%s,%s) on conflict (organization_id,content_tag) do nothing""",
                    (org, str(draft.item_id), key[3], key[2], url))
        return {"url": url, "content_tag": key[3], "item_id": draft.item_id}


def logged(cur, org, start, end):
    cur.execute("""select e.*,i.external_id,l.url as sent_link from marketing_organic_enquiries e
                   left join marketing_content_items i on (e.organization_id,e.item_id)=(i.organization_id,i.id)
                   left join marketing_organic_links l on (e.organization_id,e.content_tag)=(l.organization_id,l.content_tag)
                   where e.organization_id=%s and e.enquiry_date between %s and %s
                   order by e.enquiry_date desc,e.updated_at desc""", (org, start, end))
    return cur.fetchall()


def verified_counts(rows):
    counts, seen = Counter(), set()
    for r in rows:
        key = r["platform"], r["conversation"].casefold()
        if key in seen:
            continue
        seen.add(key)
        if r["is_test"] or r["evidence"] not in VERIFIED or r.get("genuine") is False:
            continue
        counts[r["platform"], r.get("external_id")] += 1
    return [{"source": source, "external_id": external_id, "count": count}
            for (source, external_id), count in counts.items()]


def enquiry_totals(cur, org, start, end):
    cur.execute("select to_regclass('public.marketing_organic_enquiries') as present")
    return verified_counts(logged(cur, org, start, end)) if cur.fetchone()["present"] else []


def record(org, entry, identifier=None, contact=None):
    values = entry.model_dump(mode="json", exclude={"genuine"})
    values["conversation"] = entry.conversation.casefold()
    with database() as cur:
        if contact and contact.traffic_source == "Paid":
            from backend import meta_accounts
            cur.execute("""select distinct data->>'campaign_id' as campaign from marketing_meta_ads_resources
                           where organization_id=%s and kind='ads' and resource_id=%s
                           and (account_id=%s or (account_id=%s and resource_id=any(%s)))""",
                        (org,contact.ad,meta_accounts.PRIMARY,meta_accounts.SECONDARY,list(meta_accounts.APPROVED)))
            matches = cur.fetchall()
            if len(matches)!=1 or not matches[0]["campaign"]:
                raise HTTPException(422,"Choose a saved ad with a known campaign.")
        if entry.item_id:
            cur.execute("""select published_at from marketing_content_items
                           where organization_id=%s and id=%s and source=%s""",
                        (org, str(entry.item_id), entry.platform))
            item = cur.fetchone()
            if not item or not local_day(item["published_at"]) or local_day(item["published_at"]) > entry.enquiry_date:
                raise HTTPException(422, "Select a post published on this platform by the enquiry date.")
        if entry.content_tag:
            cur.execute("""select 1 from marketing_organic_links l join marketing_content_items i
                           on (i.organization_id,i.id)=(l.organization_id,l.item_id)
                           where l.organization_id=%s and l.content_tag=%s and i.source=%s""",
                        (org, entry.content_tag, entry.platform))
            if not cur.fetchone():
                raise HTTPException(422, "Choose a registered link for this platform.")
        if entry.order_reference:
            cur.execute("""select order_id from marketing_shopify_orders where organization_id=%s
                           and eligible and order_id=%s""", (org, entry.order_reference))
            if len(cur.fetchall()) != 1:
                raise HTTPException(422, "Use a unique eligible Shopify order ID from this organization.")
        params = dict(values, org=org, id=str(identifier))
        if identifier:
            cur.execute("""update marketing_organic_enquiries set platform=%(platform)s,conversation=%(conversation)s,
                enquiry_date=%(enquiry_date)s,item_id=%(item_id)s,model=%(model)s,category=%(category)s,
                discount_code=%(discount_code)s,content_tag=%(content_tag)s,status=%(status)s,
                order_reference=%(order_reference)s,evidence=%(evidence)s,is_test=%(is_test)s,updated_at=now()
                where organization_id=%(org)s and id=%(id)s and to_jsonb(marketing_organic_enquiries)->>'traffic_source' is null returning id""", params)
        else:
            cur.execute("""insert into marketing_organic_enquiries (organization_id,platform,conversation,enquiry_date,
                item_id,model,category,discount_code,content_tag,status,order_reference,evidence,is_test)
                values (%(org)s,%(platform)s,%(conversation)s,%(enquiry_date)s,%(item_id)s,%(model)s,
                %(category)s,%(discount_code)s,%(content_tag)s,%(status)s,%(order_reference)s,%(evidence)s,%(is_test)s)
                returning id""", params)
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Enquiry not found.")
        if contact:
            paid = contact.traffic_source == "Paid"
            cur.execute("""update marketing_organic_enquiries set traffic_source=%s,paid_campaign_id=%s,paid_ad_id=%s
                           where organization_id=%s and id=%s""",
                        (contact.traffic_source,matches[0]["campaign"] if paid else None,contact.ad if paid else None,org,row["id"]))
        return row


def register_routes(app, editor):
    prefix = "/orgs/{org}/content"
    admin = [Depends(editor)]

    @app.post(prefix + "/marketing-contact", dependencies=admin)
    def marketing_contact(org: str, contact: MarketingContact):
        evidence = {"Paid":EVIDENCE[3],"Organic":EVIDENCE[1]}.get(contact.traffic_source,EVIDENCE[0])
        try:
            entry = Enquiry(**contact.model_dump(exclude={"traffic_source","ad"}),status="New",evidence=evidence)
            return record(org,entry,contact=contact)
        except ValueError:
            raise HTTPException(422,"Check the date and product details.") from None
        except UniqueViolation:
            raise HTTPException(409,"This conversation is already recorded.") from None

    @app.post(prefix + "/product-links", dependencies=admin)
    def create_link(org: str, draft: ProductLink):
        return register(org, draft)

    @app.get(prefix + "/enquiries", dependencies=admin)
    def list_entries(org: str, start: date, end: date):
        if not 0 <= (end - start).days <= 365:
            raise HTTPException(422, "Choose up to 366 consecutive days.")
        with database() as cur:
            return logged(cur, org, start, end)

    def save(org, entry, identifier=None):
        try:
            return record(org, entry, identifier)
        except UniqueViolation:
            raise HTTPException(409, "Conversation already logged. Open the original enquiry to update it.") from None

    @app.post(prefix + "/enquiries", dependencies=admin)
    def create(org: str, entry: Enquiry):
        return save(org, entry)

    @app.put(prefix + "/enquiries/{identifier}", dependencies=admin)
    def edit(org: str, identifier: UUID, entry: Enquiry):
        return save(org, entry, identifier)
