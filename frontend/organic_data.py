"""Read-only organic reporting adapters. Missing observations never imply zero."""
import json
from datetime import datetime, timedelta, timezone
from math import isfinite

from frontend.visibility import facebook_kind, facebook_latest

PLATFORMS = {"Facebook": "facebook", "Instagram": "instagram", "Reddit": "reddit", "Shopify Blog": "shopify"}


def publication_items(items, start, end, recent=True):
    if not recent:
        return items
    result = []
    for item in items:
        try:
            timestamp = datetime.fromisoformat(str(item.get("published_at", "")).replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                continue
            if start <= timestamp.astimezone(timezone.utc).date() <= end:
                result.append(item)
        except (TypeError, ValueError):
            continue
    return result


def days(start, end):
    return [str(start + timedelta(days=i)) for i in range((end - start).days + 1)]


def scoped_items(items, platform, selected=None):
    return [i for i in items if (platform == "All Organic" or i["source"] == PLATFORMS[platform])
            and (selected is None or i["id"] == selected)]


def published(items, sources, platform, start, end):
    source = PLATFORMS[platform]
    rows = [i for i in items if i["source"] == source]
    if not rows and not any(r["source"] == source and r["status"] == "succeeded" for r in sources):
        return None
    if any(not i.get("published_at") for i in rows):
        return None
    return sum(str(start) <= str(i["published_at"])[:10] <= str(end) for i in rows)


def series(rows, report, metric):
    """Only one property/timezone/currency; deduplicate row identities, not values."""
    rows = [r for r in rows if r.get("report") == report]
    scopes = {(r.get("source_account"), r.get("timezone"), r.get("currency")) for r in rows}
    if len(scopes) != 1:
        return {}
    unique = {(r.get("item_id"), str(r["day"]), r.get("segment", "")): r for r in rows}
    grouped = {}
    for row in unique.values():
        grouped.setdefault(str(row["day"]), []).append(row["metrics"].get(metric))
    return {day: sum(values) if all(type(v) in (int, float) and isfinite(v) for v in values) else None
            for day, values in grouped.items()}


def observations(items, details):
    result = []
    for item in items:
        data = details.get(item["id"], {})
        for row in data.get("daily", []):
            result.append({**row, "item_id": item["id"]})
    return result


def metrics(items, details, page=None):
    """Keep measurement definitions separate, including mixed GA4 context."""
    result = {}
    blog = [i for i in items if i["source"] == "shopify"]
    if blog:
        rows = observations(blog, details)
        for label, report, field in (
            ("Google organic search impressions", "gsc_page", "impressions"),
            ("Google organic search clicks", "gsc_page", "clicks"),
            ("Article views · all traffic", "ga4_views", "screenPageViews"),
            ("Article landing sessions · all traffic", "ga4_landing", "sessions"),
            ("GA4 purchases · all article landing traffic", "ga4_landing", "ecommercePurchases"),
        ):
            result[label] = series(rows, report, field)
        organic = []
        for row in rows:
            if row["report"] != "ga4_traffic":
                continue
            segment = json.loads(row.get("segment") or "{}")
            if segment.get("traffic_scope") == "landing_sessions" and segment.get("sessionDefaultChannelGroup") in {
                "Organic Search", "Organic Social", "Organic Shopping", "Organic Video"}:
                organic.append(row)
        result["Organic article landing sessions"] = series(organic, "ga4_traffic", "sessions")
        result["Organic article engaged sessions"] = series(organic, "ga4_traffic", "engagedSessions")
        sessions = result["Organic article landing sessions"]
        engaged = result["Organic article engaged sessions"]
        result["GA4 organic engagement rate"] = {d: engaged.get(d) / v if v and engaged.get(d) is not None else None
                                                   for d, v in sessions.items()}
    facebook = [i for i in items if i["source"] == "facebook"]
    tagged = [{**r, "report": "tagged"} for i in facebook for r in details.get(i["id"], {}).get("tagged_landing", [])]
    if facebook:
        result["Facebook uniquely tagged landing sessions"] = series(tagged, "tagged", "sessions")
        result["GA4 purchases · Facebook unique tags"] = series(tagged, "tagged", "ecommercePurchases")
    if page is not None:
        # Reuse version deduplication and daily net-follows calculation from the existing Page report.
        from frontend.facebook_analytics import page_rows
        rows = page_rows(page, "1900-01-01", "1900-01-01")
        for metric, label in (("page_video_views_organic", "Facebook organic 3-second video views"),
                              ("net_follows", "Facebook net follows · Page-wide")):
            selected = [r for r in rows if r["metric"] == metric and r["basis"] == "day"]
            # Separate Pages can have overlapping audiences; do not add their followers.
            if len({r["page_id"] for r in selected}) != 1:
                result[label] = {}
            else:
                result[label] = {str(r["day"]): r["value"] for r in selected}
    return result


def total(values, start, end):
    present = [values[d] for d in days(start, end) if values.get(d) is not None]
    return sum(present) if present else None


def engagement_rate(values, start, end):
    sessions = values.get("Organic article landing sessions", {})
    engaged = values.get("Organic article engaged sessions", {})
    dates = [d for d in days(start, end) if sessions.get(d) is not None or engaged.get(d) is not None]
    if not dates or any(sessions.get(d) is None or engaged.get(d) is None for d in dates):
        return None
    denominator = sum(sessions[d] for d in dates)
    return sum(engaged[d] for d in dates) / denominator if denominator else None


def comparable(current, previous, start, end, prior_start, prior_end):
    if not all(current.get(d) is not None for d in days(start, end)) or not all(
            previous.get(d) is not None for d in days(prior_start, prior_end)):
        return None
    now, old = total(current, start, end), total(previous, prior_start, prior_end)
    return f"{(now / old - 1):+.1%}" if old else None


def lifetime_observations(data, end):
    return [r for r in data.get("lifetime_snapshots", data.get("snapshots", []))
            if str(r.get("observed_day", r.get("observed_at", "")))[:10] <= str(end)]


def content_rows(items, details, start, end, errors, mode="Lifetime Performance"):
    result = []
    for item in items:
        data = details.get(item["id"], {})
        values = metrics([item], details)
        blog = item["source"] == "shopify"
        value = lambda label: total(values.get(label, {}), start, end)
        result.append({"Content": item["title"], "Content ID": item["id"],
                       "Platform ID": data.get("metadata", {}).get("external_id"),
                       "Platform": next((k for k, v in PLATFORMS.items() if v == item["source"]), item["source"]),
                       "Content type": "Article" if blog else facebook_kind(item, data.get("metadata", {})),
                       "Publication date (UTC)": item.get("published_at"), "URL": item.get("url"),
                       "Views / Impressions": value("Google organic search impressions") if blog else None,
                       "Visibility definition": "Google organic search impressions" if blog else "Period activity unavailable; lifetime observations in details",
                       "Reach": None, "Likes / Reactions": None, "Comments": None, "Shares": None, "Saves": None,
                       "Total engagements": None, "Engagement rate": engagement_rate(values, start, end) if blog else None,
                       "Engaged website sessions": value("Organic article engaged sessions") if blog else None,
                       "Engagement rate definition": "GA4 organic engaged landing sessions / organic landing sessions" if blog else "Unavailable",
                       "Link clicks": value("Google organic search clicks") if blog else None,
                       "Website sessions": value("Organic article landing sessions" if blog else "Facebook uniquely tagged landing sessions"),
                       "Conversions": value("GA4 purchases · Facebook unique tags") if not blog else None,
                       "Data status": "Error" if item["id"] in errors else "Partial" if any(
                           value(k) is not None for k in values) else "Unavailable"})
        row = result[-1]
        row["Performance basis"] = "Selected Period Performance"
        row["Website reporting period"] = f"{start} to {end}"
        if item["source"] == "instagram":
            latest = max(lifetime_observations(data, end), key=lambda r: str(r["observed_at"]), default={})
            if mode != "Lifetime Performance":
                if latest:
                    row["Visibility definition"] = "Period data unavailable; lifetime data available"
                continue
            values = latest.get("metrics", {})
            row["Performance basis"] = mode
            row["Observed at (UTC)"] = latest.get("observed_at")
            row["Visibility definition"] = "Instagram lifetime media views · distribution unspecified"
            mapping = {"Views / Impressions": "views", "Reach": "reach", "Likes / Reactions": "likes",
                       "Comments": "comments", "Shares": "shares", "Saves": "saved", "Total engagements": "total_interactions"}
            for label, field in mapping.items():
                row[label] = values.get(field)
            for label, field in (("Reel watch time (seconds)", "ig_reels_video_view_total_time"),
                                 ("Reel average watch time (seconds)", "ig_reels_avg_watch_time")):
                raw = values.get(field)
                row[label] = raw / 1000 if type(raw) in (int, float) else None
            row["Engagement rate definition"] = "Unavailable; no rate inferred"
            row["Data status"] = "Error" if item["id"] in errors else "Partial" if any(row[k] is not None for k in mapping) else "Unavailable"
            continue
        if item["source"] != "facebook":
            continue
        latest = facebook_latest(lifetime_observations(data, end), facebook_kind(item, data.get("metadata", {})))
        if mode != "Lifetime Performance":
            if latest["observed_at"]:
                row["Visibility definition"] = "Period data unavailable; lifetime data available"
            continue
        row["Performance basis"] = mode
        row["Observed at (UTC)"] = latest["observed_at"]
        row["Visibility definition"] = "Lifetime media views; may include paid distribution"
        mapping = {"Views / Impressions": "post_media_view", "Unique media viewers": "post_total_media_view_unique",
                   "Likes / Reactions": "reactions", "Comments": "comments", "Shares": "shares",
                   "Link clicks": "link_clicks", "Reel plays": "fb_reels_total_plays"}
        for label, field in mapping.items():
            row[label] = latest.get(field)
        for label, field in (("Reel watch time (seconds)", "post_video_view_time"),
                             ("Reel average watch time (seconds)", "post_video_avg_time_watched")):
            raw = latest.get(field)
            row[label] = raw / 1000 if type(raw) in (int, float) else None
        engagement = [latest.get(k) for k in ("reactions", "comments", "shares")]
        row["Total engagements"] = sum(engagement) if all(type(v) in (int, float) for v in engagement) else None
        row["Engagement rate"] = latest["interactions_per_media_view"]
        row["Engagement rate definition"] = "Lifetime reactions + comments + shares / media views"
        row["Data status"] = "Error" if item["id"] in errors else "Partial" if any(
            row[k] is not None for k in (*mapping, "Reel watch time (seconds)", "Website sessions", "Conversions")) else "Unavailable"
    return result
