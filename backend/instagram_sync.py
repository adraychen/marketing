"""Instagram discovery and immutable lifetime observations."""
from datetime import datetime
from backend.organic_scope import REPORT_ZONE
import re

import httpx

from backend import content_repository as repo
from backend.connectors import instagram
from backend.connectors.content import ContentError
from backend.repositories import database


def sync(client, org, page, identifier, token, version, fallback=None):
    if not token or not (page or identifier):
        for name in ("instagram", "instagram_insights"):
            repo.sync_status(org, name, "skipped", message="Check CONTENT_INSTAGRAM_ACCOUNT_ID or CONTENT_META_PAGE_ID and CONTENT_META_PAGE_ACCESS_TOKEN or CONTENT_INSTAGRAM_ACCESS_TOKEN.")
        return True
    try:
        if not re.fullmatch(r"v[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9]+", identifier or page):
            raise ContentError("Use a numeric Instagram account/Page ID and a valid Graph API version.")
        def discover(credential):
            account_id = identifier or instagram.account(client, page, credential, version)
            return account_id, list(instagram.media(client, account_id, credential, version)), credential

        identifier, items, token = instagram.authorized_read(token, fallback, discover)
        with database() as cur:
            repo.write_items(cur, org, "instagram", identifier, items)
            repo.metric_cooldown(client,cur,org,"instagram",identifier,version)
            stored = repo.read_items(cur, org, "instagram", identifier)
        repo.sync_status(org, "instagram", "succeeded", len(items))
    except (ContentError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        repo.sync_status(org, "instagram", "failed", message=str(exc) if isinstance(exc, ContentError) else "Instagram discovery failed.")
        repo.sync_status(org, "instagram_insights", "skipped", message="Discovery failed. Prior observations retained.")
        return True
    count, incomplete, first_issue = 0, False, None
    for item in stored:
        metrics = instagram.insights(client, item["external_id"], token, version, item["data"].get("content_type"))
        states = metrics["availability"]
        reported = any(s == "Reported" for s in states.values())
        # Optional discovery fields do not invalidate the core feed.
        from backend.reel_fields import SUPPLEMENT
        incomplete |= any(s != "Reported" for k,s in states.items() if k not in SUPPLEMENT)
        for key, state in states.items():
            if state != "Reported" and key not in SUPPLEMENT:
                reason = metrics.get("diagnostics", {}).get(key, state)
                first_issue = first_issue or f"{key} — {reason}. Check Instagram Insights access or retry after processing."
        # Preserve last successful data when the entire request is denied or fails.
        if reported:
            with database() as cur:
                repo.write_snapshot(cur, org, item["id"], datetime.now(REPORT_ZONE).date(), version, metrics)
            count += 1
        if set(states.values()) & {"Authentication failed", "Rate limited"}:
            break
    repo.sync_status(org, "instagram_insights", "partial" if incomplete and count else "failed" if incomplete else "succeeded",
                     count, first_issue)
    return incomplete
