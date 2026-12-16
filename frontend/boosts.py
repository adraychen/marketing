"""Optional placement comparison for original posts. Never a source of new totals."""
from collections import defaultdict
from math import fsum

import streamlit as st

from backend.organic_scope import MEDIA, measurement
from frontend.client import call, APIError
from frontend.meta_ads import load_report
from frontend.views import table


def facebook_delivery(meta):
    ids = {a["id"]: a.get("creative") or {} for a in meta.get("ads", [])}
    for r in meta.get("platform_daily", []):
        if r["publisher_platform"] != "facebook":
            continue
        creative = ids.get(r["ad_id"], {})
        yield {"Ad ID": r["ad_id"], "Day": r["day"], "Ad account": r.get("account_id"),
               "Source media ID": creative.get("object_story_id"),
               "Effective media ID": creative.get("effective_object_story_id"),
               "Currency": r.get("currency"), "Spend": r.get("spend"), "Impressions": r.get("impressions"),
               "Ad clicks": r.get("clicks"), "Coverage": "Covered" if meta.get("platform_coverage")
               and not meta.get("stale") and meta.get("platform_status", {}).get("state") == "available" else "Partial"}


def comparison(posts, platform, delivery):
    originals = {str(p["Platform ID"]): p for p in posts if p["Platform"] == platform and p.get("Platform ID")}
    matched, seen = defaultdict(list), set()
    for row in delivery:
        ids = {str(row[k]) for k in ("Source media ID", "Effective media ID") if row.get(k)}
        found = ids & originals.keys()
        key = row.get("Ad account"), row.get("Ad ID"), row.get("Day")
        if not row.get("Ad ID") or len(found) != 1 or key in seen:
            continue
        seen.add(key)
        matched[found.pop(), row.get("Currency")].append(row)

    results = []
    for (identifier, currency), rows in matched.items():
        post = originals[identifier]
        def total(field):
            if all(measurement(r.get(field)) for r in rows):
                return fsum(r[field] for r in rows)
        results.append({"Platform": platform, "Original post": post["Content"],
                        "Organic media views · lifetime": post.get(MEDIA),
                        "Organic views observed (UTC)": post.get(MEDIA + " observed (UTC)"),
                        "Paid spend · selected dates": total("Spend") if currency else None,
                        "Currency": currency, "Paid impressions · selected dates": total("Impressions"),
                        "Paid ad clicks · selected dates": total("Ad clicks"),
                        "Paid coverage": "Covered" if all(r.get("Coverage") == "Covered" for r in rows) else "Partial"})
    return results


def show(base, posts, start, end):
    networks = {p["Platform"] for p in posts} & {"Facebook", "Instagram"}
    if not networks:
        return
    with st.expander("Boost comparison · organic post and paid delivery", expanded=False):
        st.caption("Original posts stay in the table above. Paid placements below are already in Paid Ads. "
                   "Choose Lifetime Performance for organic views. Paid activity uses the selected dates. "
                   "A boost alone cannot identify the source of enquiries, visits or sales.")
        if not st.checkbox("Check for matching paid placements", key="boost-comparison:" + base):
            return
        for platform in sorted(networks):
            try:
                if platform == "Facebook":
                    delivery = facebook_delivery(load_report(base, start, end))
                else:
                    delivery = call(base + "/content/instagram-campaigns",
                                    params={"start": str(start), "end": str(end)}, timeout=60)
                rows = comparison(posts, platform, delivery)
            except APIError:
                st.info(f"{platform} placement matching is unavailable. Check Paid Ads coverage.")
                continue
            if rows:
                table(rows, download_name=f"boost-comparison-{platform}-{start}-{end}.csv")
            else:
                st.caption(f"{platform} · No verified placement match for these posts. Boost status is unknown.")
        st.caption("Matches use original post or media IDs from current creative metadata. "
                   "Only the matching platform’s placements appear. Blank organic figures lack a verified breakdown.")
