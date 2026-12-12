"""Owned Instagram professional media via Facebook Login; read-only Graph requests."""
import math
import re

from backend.connectors.content import ContentError, facebook_reader

METRICS = ("views", "reach", "likes", "comments", "saved", "shares", "total_interactions")
REEL_METRICS = ("ig_reels_avg_watch_time", "ig_reels_video_view_total_time")


def authorized_read(primary, fallback, fetch):
    """Retry a denied read once, before any catalog writes."""
    try:
        return fetch(primary)
    except ContentError as exc:
        if not fallback or fallback == primary or not str(exc).endswith(("Authentication failed", "Permission unavailable")):
            raise
        return fetch(fallback)


def account(client, page, token, version):
    states = {}
    body = facebook_reader(client, token, states)(
        f"https://graph.facebook.com/{version}/{page}", {"fields": "instagram_business_account"}, "account")
    identifier = (body.get("instagram_business_account") or {}).get("id")
    if not identifier or not re.fullmatch(r"[0-9]+", identifier):
        raise ContentError("Instagram account unavailable. Link a professional Instagram account to the Page and authorize instagram_basic and instagram_manage_insights. " + states.get("account", ""))
    return identifier


def media(client, identifier, token, version):
    states, seen = {}, set()
    read = facebook_reader(client, token, states)
    params = {"fields": "id,caption,media_type,media_product_type,permalink,timestamp", "limit": 100}
    while True:
        body = read(f"https://graph.facebook.com/{version}/{identifier}/media", params, "media")
        if not isinstance(body.get("data"), list):
            raise ContentError("Instagram media discovery failed: " + states.get("media", "Invalid response"))
        for row in body["data"]:
            if row.get("media_product_type") == "STORY":
                continue
            kind = "reel" if row.get("media_product_type") == "REELS" else {
                "IMAGE": "photo", "CAROUSEL_ALBUM": "carousel", "VIDEO": "video"}.get(row.get("media_type"), "unknown")
            yield {"external_id": row["id"], "title": (row.get("caption") or "Instagram " + kind)[:250],
                   "url": row["permalink"], "published_at": row["timestamp"],
                   "data": {"content_type": kind, "message": row.get("caption"), "instagram_account_id": identifier,
                            "media_product_type": row.get("media_product_type")}}
        paging = body.get("paging") or {}
        if not paging.get("next"):
            break
        cursor = (paging.get("cursors") or {}).get("after")
        if not cursor or cursor in seen or len(seen) >= 1000:
            raise ContentError("Instagram media pagination incomplete; previous catalog retained.")
        seen.add(cursor)
        params = {**params, "after": cursor}  # Never follow a token-bearing paging URL.


def insights(client, identifier, token, version, kind):
    states, result = {}, {}
    read = facebook_reader(client, token, states)
    for metric in (*METRICS, *(REEL_METRICS if kind == "reel" else ())):
        body = read(f"https://graph.facebook.com/{version}/{identifier}/insights",
                    {"metric": metric, "period": "lifetime"}, metric)
        for entry in body.get("data", []):
            if entry.get("name") != metric or entry.get("period") not in (None, "lifetime"):
                continue
            values = entry.get("values") or []
            value = (entry.get("total_value") or {}).get("value", values[-1].get("value") if values else None)
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                result[metric] = value
                states[metric] = "Reported"
    return {**result, "availability": states, "period": "lifetime", "source": "Instagram Graph API"}
