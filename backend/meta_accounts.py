"""Reviewed Meta assets. No discovery result can expand reporting access."""
from datetime import date
from urllib.parse import urlsplit

LAUNCH = date(2026, 12, 16)
PRIMARY = "2966294073730346"
SECONDARY = "1684581933007896"
LABELS = {"": "All Okoo advertising accounts", PRIMARY: "Primary Okoo account",
          SECONDARY: "Secondary Okoo account"}
ACCOUNTS = (PRIMARY, SECONDARY)

# The account snapshot and success record use the same transaction timestamp.
# A later failed, skipped or partial run invalidates inference from an empty result.
SPEND_ACCOUNTS = """
    select a.account_id,a.data,a.synced_from,a.synced_through,a.synced_at,
           (r.status='succeeded' and r.finished_at=a.synced_at
            and r.counts->>'start'=a.synced_from::text
            and r.counts->>'end'=a.synced_through::text
            and r.counts->>'placements'='available'
            and r.counts->>'daily_ad_rows'=(select count(*)::text from marketing_meta_ads_daily d
                where d.organization_id=a.organization_id and d.account_id=a.account_id
                  and d.day between a.synced_from and a.synced_through)) as spend_verified
    from marketing_meta_ads_accounts a
    left join lateral (
        select status,finished_at,counts from marketing_meta_ads_sync_runs
        where organization_id=a.organization_id and account_id=a.account_id
        order by finished_at desc, (status='succeeded') asc limit 1
    ) r on true where a.organization_id=%s order by a.account_id
"""
# Verified via Ads Manager and the production Graph response, 2026-12-19.
INSTAGRAM_BOOST = "120250533577790543"
# Ads Manager on 2026-12-26 and matching campaign boosted_object_id / creative source.
REVIEWED_INSTAGRAM_SOURCE = "18153897481566287"
APPROVED = {
    INSTAGRAM_BOOST: ("120250533576630543", "120250533576790543"),
    "120250533558890543": ("120250533558980543", "120250533558900543"),
}
PARENTS = {"campaigns": {pair[0] for pair in APPROVED.values()},
           "adsets": {pair[1] for pair in APPROVED.values()}, "ads": set(APPROVED)}


def selected(account=""):
    if account not in LABELS:
        raise ValueError("Unknown Meta advertising account.")
    return (account,) if account else ACCOUNTS


def allowed(account, row, kind=None):
    if account != SECONDARY:
        return account == PRIMARY
    if kind == "campaigns":
        return row.get("id") in PARENTS[kind]
    if kind == "adsets":
        return (row.get("campaign_id"), row.get("id")) in APPROVED.values()
    pair = APPROVED.get(row.get("id" if kind else "ad_id"))
    return bool(pair and pair == (row.get("campaign_id"), row.get("adset_id")))


def review(ad, campaigns):
    """Persist only an ID and evidence flags. Even strong candidates need review."""
    cr = ad.get("creative") or {}
    spec = cr.get("object_story_spec") or {}
    links = [cr.get("link_url"), (spec.get("link_data") or {}).get("link")]
    reasons = []
    if str(spec.get("page_id")) == "1448087135051498" or any(
            str(cr.get(k)).startswith("1448087135051498_") for k in ("object_story_id","effective_object_story_id")):
        reasons.append("Okoo Page")
    if str(spec.get("instagram_user_id")) == "17841452479100585":
        reasons.append("Okoo Instagram")
    for link in links:
        try:
            if link and urlsplit(link).hostname in ("okoostore.com", "www.okoostore.com"):
                reasons.append("Okoo destination")
                break
        except ValueError:
            continue
    campaign = ad.get("campaign_id")
    if campaign in PARENTS["campaigns"] or "okoo" in str(campaigns.get(campaign)).lower():
        reasons.append("Campaign match")
    return reasons or ["Unverified"]


def restrict(account, resources, daily):
    if account not in ACCOUNTS:
        raise ValueError("Unapproved Meta account")
    if account == PRIMARY:
        return resources, daily, {}
    names = {c["id"]: c.get("name") for c in resources["campaigns"]}
    pending = {r["ad_id"]: ["Delivery only"] for r in daily if not allowed(account, r)}
    pending.update({ad["id"]: review(ad, names) for ad in resources["ads"] if not allowed(account, ad, "ads")})
    clean = {kind: [r for r in rows if allowed(account, r, kind)] for kind, rows in resources.items()}
    return clean, [r for r in daily if allowed(account, r)], pending
