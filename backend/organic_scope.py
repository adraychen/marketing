"""Read-only scope policy shared by API summaries, UI, exports and reports."""
import json
from datetime import datetime, timezone
from decimal import Decimal
from math import isfinite
from zoneinfo import ZoneInfo

from backend.connectors.content import organic_media_views

POLICY_VERSION = "organic-2026-12-15.1"
REPORT_ZONE = ZoneInfo("America/Toronto")
VIDEO = "Organic 3-second video views"
MEDIA = "Organic media views"
IMPRESSIONS = "Organic impressions"
REACH = "Organic reach"
GRAPH_VERSIONS = {"v26.0"}
NO_SPLIT = "Organic breakdown unavailable"

# Instagram Media Insights, not account totals, Ads Insights or public counters.
# https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights
IG_ORGANIC = {"views", "likes", "comments", "total_interactions"}
IG_MIXED = {"total_views", "total_likes", "total_comments"}
FB_VIEW = "post_media_view_organic"
FB_MIXED = {"post_media_view", "post_total_media_view_unique", "reactions", "comments",
            "shares", "post_clicks", "post_clicks_by_type", "link_clicks", "outbound_clicks"}
PAGE_ORGANIC = {"page_video_views_organic"}
ORGANIC_CHANNELS = {"Organic Search", "Organic Social", "Organic Shopping", "Organic Video"}


def measurement(value):
    return type(value) in (int, float, Decimal) and isfinite(value) and value >= 0


def utc(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def local_day(value):
    stamp = utc(value)
    return stamp.astimezone(REPORT_ZONE).date() if stamp else None


def metric_scope(source, field):
    if source == "instagram":
        if field in IG_ORGANIC:
            return "organic"
        if field in IG_MIXED:
            return "mixed"
    if source == "facebook":
        if field == FB_VIEW:
            return "organic"
        if field in FB_MIXED:
            return "mixed"
        if field == "post_media_view_paid":
            return "paid"
    if source == "facebook_page":
        if field in PAGE_ORGANIC:
            return "organic"
        if field == "page_video_views_paid":
            return "paid"
    return "unknown"


def compatible(row, field):
    # An explicit contradiction overrides even an otherwise allowlisted name.
    for record in (row, row.get("metrics") or {}):
        scopes = record.get("metric_scopes") or {}
        if not isinstance(scopes, dict) or scopes.get(field, record.get("scope", "organic")) != "organic":
            return False
    return True


def social_metrics(source, observation):
    """Project one stored observation. Never repair a missing split from a total."""
    raw = observation.get("metrics") or {}
    if (observation.get("api_version") not in GRAPH_VERSIONS or not utc(observation.get("observed_at"))
            or observation.get("platform", source) != source or observation.get("test") or raw.get("test")):
        return {}
    if any(r.get("period", "lifetime") != "lifetime" for r in (observation, raw)):
        return {}
    if source == "instagram":
        if raw.get("source") != "Instagram Graph API" or raw.get("object_type", "media") != "media":
            return {}
        candidates = {key: raw.get(key) for key in IG_ORGANIC}
    elif source == "facebook":
        # v26 post_media_view supports is_from_ads. No such breakdown is
        # requested for unique viewers, reactions, clicks or video time.
        if (raw.get("source", "Facebook Graph API") != "Facebook Graph API" or
                raw.get("object_type", "post") != "post" or raw.get("breakdown", "is_from_ads") != "is_from_ads"):
            return {}
        value = raw.get(FB_VIEW)
        if value is not None and not (raw.get("breakdown") == "is_from_ads" or
                                      (raw.get("availability") or {}).get(FB_VIEW) == "Reported"):
            value = None
        if "ad_segments" in raw and (not isinstance(raw["ad_segments"], dict) or
                                     raw["ad_segments"].get("non_ad") != value):
            return {}
        split = raw.get("post_media_view")
        if isinstance(split, dict) and ("organic" in split or "is_from_ads" in split):
            legacy = organic_media_views({"values": [{"value": split}]})
            if value is not None and legacy is not None and legacy != value:
                return {}
            if value is None:
                value = legacy
        candidates = {FB_VIEW: value}
    else:
        return {}
    states = raw.get("availability") or {}
    return {key: value for key, value in candidates.items()
            if metric_scope(source, key) == "organic" and compatible(observation, key)
            and states.get(key, "Reported") == "Reported" and measurement(value)}


def organic_post(observation):
    """Safe for serialization. Leave the original snapshot available to diagnostics."""
    raw = observation.get("metrics") or {}
    values = social_metrics("facebook", observation)
    state = (raw.get("availability") or {}).get(FB_VIEW)
    if FB_VIEW not in values:
        state = state if state and state != "Reported" else NO_SPLIT
    return {**{k: observation[k] for k in ("id", "observed_day", "observed_at", "api_version") if k in observation},
            "metrics": {**values, "availability": {FB_VIEW: "Reported" if FB_VIEW in values else state}}}


def article_activity(rows):
    """Search Console organic search and GA4's explicit organic session groups only."""
    result = []
    for row in rows:
        report = row.get("report")
        scope = None
        if report in ("gsc_page", "gsc_query"):
            fields = ("clicks", "impressions", "position", "ctr")
        elif report == "ga4_traffic":
            try:
                segment = json.loads(row.get("segment") or "{}")
            except (ValueError, TypeError):
                continue
            if not isinstance(segment, dict) or segment.get("sessionDefaultChannelGroup") not in ORGANIC_CHANNELS:
                continue
            medium = str(segment.get("sessionMedium", "")).strip().lower()
            if medium and medium not in {"organic", "organic_social", "organic_search", "organic_video",
                                         "organic_shopping", "social", "social-network", "social-media",
                                         "sm", "social network", "social media", "referral"}:
                continue
            scope = segment.get("traffic_scope")
            fields = {"landing_sessions": ("sessions", "engagedSessions", "userEngagementDuration"),
                      "article_views": ("screenPageViews", "userEngagementDuration")}.get(scope)
            if not fields or "destination_path" in segment:
                continue
        else:
            continue
        raw = row.get("metrics") or {}
        values = {k: raw[k] for k in fields if measurement(raw.get(k)) and compatible(row, k)}
        result.append({**{k: row[k] for k in ("item_id", "day", "segment", "report", "source_account",
                                               "timezone", "currency") if k in row},
                       "traffic_scope": scope, "metrics": values})
    return result


def organic_page(data):
    """Keep Page observations separate from content and from manual evidence."""
    return {**data,
            "page": [r for r in data["page"] if r["metric"] in PAGE_ORGANIC and r["basis"] == "day"
                     and r.get("api_version") in GRAPH_VERSIONS and r.get("page_id") and utc(r.get("collected_at"))
                     and r.get("availability", "Reported") == "Reported" and not r.get("test")
                     and compatible(r, r["metric"]) and measurement(r.get("value"))],
            "availability": [r for r in data.get("availability", []) if r["metric"] in PAGE_ORGANIC],
            "manual": [r for r in data.get("manual", []) if not r.get("item_id")
                       and r["metric"] in PAGE_ORGANIC | {"page_organic_views"}
                       and compatible(r, r["metric"]) and measurement(r.get("value"))]}


def projected_details(item, end):
    """Public content responses cannot feed mixed measurements to stale clients."""
    source = item.get("source")
    if source not in ("facebook", "instagram"):
        return {**item, "daily": article_activity(item.get("daily", [])), "tagged_landing": [],
                "snapshots": [], "latest_lifetime": None, "lifetime_snapshots": []}

    def safe(row):
        raw = row.get("metrics") or {}
        values = social_metrics(source, row)
        metrics = {**values, "period": "lifetime",
                   "source": "Facebook Graph API" if source == "facebook" else "Instagram Graph API",
                   "availability": dict(raw.get("availability") or {}), "diagnostics": raw.get("diagnostics", {})}
        if FB_VIEW in values:
            metrics["breakdown"] = "is_from_ads"
            metrics["ad_segments"] = {"non_ad": values[FB_VIEW]}
        for key in (IG_ORGANIC if source == "instagram" else {FB_VIEW}):
            if key in raw and key not in values and metrics["availability"].get(key, "Reported") == "Reported":
                metrics["availability"][key] = "Organic scope unverified"
        return {"observed_day": local_day(row["observed_at"]), "observed_at": utc(row["observed_at"]),
                "api_version": row.get("api_version"), "platform": source, "metrics": metrics}

    history = [safe(r) for r in item.get("history", []) if utc(r.get("observed_at"))]
    historical = [r for r in history if r["observed_day"] <= end]
    # The UI needs only the last attempt and last two eligible samples per metric
    # for both cutoffs. Avoid shipping the full history with every request.
    def recent(rows):
        keep = rows[:1]
        for field in sorted(IG_ORGANIC if source == "instagram" else {FB_VIEW}):
            keep += [r for r in rows if field in r["metrics"]][:2]
        return sorted({r["observed_at"]: r for r in keep}.values(), key=lambda r: r["observed_at"])

    return {"metadata": item["metadata"], "links": item["links"], "daily": [], "tagged_landing": [],
            "snapshots": [safe(r) for r in item["snapshots"]], "lifetime_snapshots": recent(historical),
            "latest_lifetime": history[0] if history else None, "latest_samples": recent(history),
            "organic_policy": POLICY_VERSION}


def instagram_period(rows, start, end):
    fields = {"views": "Views", "reach": "Accounts reached", "total_interactions": "Interactions"}
    result, times = {}, {}
    for row in rows:
        key = fields.get(row.get("API metric"))
        stamp = utc(row.get("Observed UTC"))
        if (not key or row.get("Metric") != key or row.get("Graph API version") not in GRAPH_VERSIONS
                or not stamp or row.get("Start") != str(start) or row.get("End") != str(end)
                or row.get("Distribution breakdown") != "media_product_type" or not row.get("Account")):
            continue
        value = row.get("Organic")
        result[key] = value if key not in result and compatible(row, key) and measurement(value) else None
        if result[key] is not None:
            times[key] = stamp.isoformat()
        else:
            times.pop(key, None)
    if times:
        result["observed_start"], result["observed_end"] = min(times.values()), max(times.values())
    return result
