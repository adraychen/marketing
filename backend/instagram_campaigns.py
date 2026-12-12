"""Join Instagram placement delivery to ad creatives and the organization's owned catalog."""
from collections import defaultdict
from decimal import Decimal

import httpx

from backend.connectors.meta_ads import Reader, MetaAdsError

SOURCE = "source_instagram_media_id"
EFFECTIVE = "effective_instagram_media_id"


def creative_ids(reader, ids):
    # Only query creative IDs already linked to this ad account in our import.
    result = {}
    ids = sorted(str(i) for i in ids if i and str(i).isdecimal())
    for offset in range(0, len(ids), 40):
        batch = ids[offset:offset+40]
        for fields in ((SOURCE, EFFECTIVE), (EFFECTIVE,), (SOURCE,)):
            try:
                response = reader.get("", {"ids": ",".join(batch), "fields": ",".join(("id", *fields))})
            except MetaAdsError as exc:
                if "code=100;" in str(exc) or "code=100]" in str(exc):
                    continue
                return result
            except httpx.HTTPError:
                return result
            for identifier in batch:
                entry = response.get(identifier) or {}
                if str(entry.get("id")) == identifier:
                    result.setdefault(identifier, {}).update(
                        {k: str(entry[k]) for k in fields if str(entry.get(k, "")).isdecimal()})
            if len(fields) == 2:
                break
    return result


def delivery(report, owned, reader):
    groups = defaultdict(list)
    for row in report.get("platform_daily", []):
        if row["publisher_platform"].lower() == "instagram":
            groups[row["campaign_id"], row["ad_id"]].append(row)
    ads = {a["id"]: a for a in report.get("ads", [])}
    creatives = {}
    for campaign, ad in groups:
        metadata = ads.get(ad, {})
        if metadata.get("campaign_id") == campaign:
            creatives[ad] = (metadata.get("creative") or {}).get("id")
    mapping = creative_ids(reader, set(creatives.values())) if reader else {}
    output = []
    for (campaign, ad), observations in sorted(groups.items()):
        latest = max(observations, key=lambda r: r["day"])
        creative = creatives.get(ad)
        link = mapping.get(creative, {})
        source, effective = link.get(SOURCE), link.get(EFFECTIVE)
        matches = sorted({source, effective}.intersection(owned))
        status = ("Matched original" if matches else "Outside original catalog" if source or effective
                  else "No Instagram ID returned" if creative in mapping else "Creative unavailable")

        def amount(key):
            values = [r.get(key) for r in observations]
            if all(v is not None for v in values):
                return float(sum(Decimal(str(v)) for v in values))

        output.append({"Campaign": latest.get("campaign_name"), "Ad": latest.get("ad_name"),
                       "Spend": amount("spend"), "Currency": latest.get("currency"),
                       "Impressions": amount("impressions"), "Ad clicks": amount("clicks"),
                       "Catalog match": status, "Source media ID": source, "Effective media ID": effective,
                       "Original URL": " | ".join(owned[m] for m in matches if owned[m]) or None,
                       "Campaign ID": campaign, "Ad ID": ad, "Creative ID": creative,
                       "Ad account": latest.get("account_id"), "Time zone": latest.get("timezone"),
                       "Coverage": "Partial" if not report.get("platform_coverage") or report.get("stale")
                                   or report.get("platform_status", {}).get("state") != "available" else "Covered"})
    return output
