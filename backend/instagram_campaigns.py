"""Join Instagram placement delivery to ad creatives and the organization's owned catalog."""
from collections import defaultdict
from decimal import Decimal

import re
from time import monotonic

import httpx

from backend.connectors.meta_ads import Reader, MetaAdsError

SOURCE = "source_instagram_media_id"
EFFECTIVE = "effective_instagram_media_id"


def _read(reader, path, params):
    try:
        return reader.get(path, params), None
    except MetaAdsError as exc:
        # Reader sanitizes upstream errors. Copy only allowlisted diagnostic codes.
        codes = re.findall(r"HTTP=\d+|(?:error_subcode|code)=\d+|rejected_field=(?:source|effective)_instagram_media_id", str(exc))
        return {}, "Meta " + (", ".join(codes) or "request failed")
    except httpx.HTTPError:
        return {}, "Network failure"


def _extract(entry, identifier):
    if not isinstance(entry, dict) or str(entry.get("id")) != identifier:
        return None
    return {k: str(entry[k]) for k in (SOURCE, EFFECTIVE) if str(entry.get(k, "")).isdecimal()}


def creative_ids(reader, ids, diagnostics=None):
    diagnostics = {} if diagnostics is None else diagnostics
    result = {}
    ids = sorted(str(i) for i in ids if i and str(i).isdecimal())
    deadline = monotonic() + 38
    fields = f"id,{SOURCE},{EFFECTIVE}"
    halt = None
    for offset in range(0, len(ids), 40):
        batch = ids[offset:offset+40]
        if halt or monotonic() >= deadline:
            break
        body, error = _read(reader, "", {"ids": ",".join(batch), "fields": fields})
        if error and re.search(r"\b(?:code=(?:190|4|17|32|613)|HTTP=(?:401|429))\b", error):
            halt = error
            break
        for identifier in batch:
            values = _extract(body.get(identifier), identifier)
            if values is not None:
                result[identifier] = values
                diagnostics[identifier] = "Batch"
                continue
            if monotonic() >= deadline or halt:
                break
            # An inaccessible creative can invalidate the whole multi-ID request.
            note = "Batch: " + (error or "missing ID")
            for selection in (fields, "id," + EFFECTIVE, "id," + SOURCE, "id"):
                if monotonic() >= deadline:
                    break
                item, failure = _read(reader, identifier, {"fields": selection})
                values = _extract(item, identifier)
                if values is not None:
                    if selection != "id":
                        result.setdefault(identifier, {}).update(values)
                    note += " / " + selection + " OK"
                    if selection == fields or selection == "id," + SOURCE:
                        break
                else:
                    note += " / " + (failure or "ID mismatch")
                    if failure and re.search(r"\b(?:code=(?:190|4|17|32|613)|HTTP=(?:401|429))\b", failure):
                        halt = failure
                        break
                    if not failure or "code=100" not in failure:
                        break
            diagnostics[identifier] = note
    for identifier in ids:
        diagnostics.setdefault(identifier, halt or "Lookup time limit")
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
    diagnostics = {}
    mapping = creative_ids(reader, set(creatives.values()), diagnostics) if reader else {}
    output = []
    for (campaign, ad), observations in sorted(groups.items()):
        latest = max(observations, key=lambda r: r["day"])
        creative = creatives.get(ad)
        link = mapping.get(creative, {})
        source, effective = link.get(SOURCE), link.get(EFFECTIVE)
        matches = sorted({source, effective}.intersection(owned))
        status = ("Matched original" if matches else "Outside original catalog" if source or effective
                  else "No Instagram ID returned" if creative in mapping else "Creative unavailable")
        diagnostic = diagnostics.get(creative, "No stored creative ID" if not creative else "Ads credentials unavailable")
        if reader and creative and creative not in mapping:
            status = ("Ads authorization expired or invalid" if "code=190" in diagnostic else
                      "Ads access denied" if "HTTP=403" in diagnostic else "Lookup incomplete")

        def amount(key):
            values = [r.get(key) for r in observations]
            if all(v is not None for v in values):
                return float(sum(Decimal(str(v)) for v in values))

        from backend.meta_purchase_metrics import purchase_totals
        purchases = purchase_totals(observations, amount("spend"), report.get("platform_coverage", False))
        output.append({"Campaign": latest.get("campaign_name"), "Ad": latest.get("ad_name"),
                       "Spend": amount("spend"), "Currency": latest.get("currency"),
                       "Impressions": amount("impressions"), "Ad clicks": amount("clicks"),
                       "Purchases": purchases["website_purchases"], "Purchase coverage": purchases["website_purchases_status"],
                       "Purchase value": purchases["website_purchase_value"], "Value coverage": purchases["website_purchase_value_status"],
                       "Catalog match": status, "Source media ID": source, "Effective media ID": effective,
                       "Original URL": " | ".join(owned[m] for m in matches if owned[m]) or None,
                       "Campaign ID": campaign, "Ad ID": ad, "Creative ID": creative,
                       "Ad account": latest.get("account_id"), "Time zone": latest.get("timezone"),
                       "Creative lookup": diagnostic,
                       "Coverage": "Partial" if not report.get("platform_coverage") or report.get("stale")
                                   or report.get("platform_status", {}).get("state") != "available" else "Covered"})
    return output
