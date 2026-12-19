"""Read-only organic reporting adapters. Missing observations never imply zero."""
from datetime import timedelta
from math import isfinite

from backend.organic_scope import (FB_VIEW, GRAPH_VERSIONS, IG_ORGANIC, NO_SPLIT, MEDIA, VIDEO, IMPRESSIONS, REACH,
                                   REPORT_ZONE, POLICY_VERSION, article_activity, organic_page, social_metrics,
                                   local_day, utc)
from frontend.visibility import facebook_kind

PLATFORMS = {"Facebook": "facebook", "Instagram": "instagram", "Reddit": "reddit", "Shopify Blog": "shopify"}


def publication_items(items, start, end, recent=True):
    if not recent:
        return items
    return [i for i in items if (day := local_day(i.get("published_at"))) and start <= day <= end]


def days(start, end):
    return [str(start + timedelta(days=i)) for i in range((end - start).days + 1)]


def scoped_items(items, platform, selected=None):
    return [i for i in items if (platform == "All Organic" or (i["source"] in ("facebook", "instagram") if platform == "Meta" else i["source"] == PLATFORMS[platform]))
            and (selected is None or i["id"] == selected)]


def published(items, sources, platform, start, end):
    source = PLATFORMS[platform]
    rows = [i for i in items if i["source"] == source]
    if not rows and not any(r["source"] == source and r["status"] == "succeeded" for r in sources):
        return None
    if any(not i.get("published_at") for i in rows):
        return None
    return len(publication_items(rows, start, end))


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
    """Scope the inputs before building any chart, card, delta or download."""
    result = {}
    blog = [i for i in items if i["source"] == "shopify"]
    if blog:
        rows = article_activity(observations(blog, details))
        for label, report, field in (
            ("Google organic search impressions", "gsc_page", "impressions"),
            ("Google organic search clicks", "gsc_page", "clicks"),
            ("Organic article views", "ga4_traffic", "screenPageViews"),
            ("Organic article landing sessions", "ga4_traffic", "sessions"),
            ("Organic article engaged sessions", "ga4_traffic", "engagedSessions"),
        ):
            scoped = rows if report == "gsc_page" else [r for r in rows if
                      r["traffic_scope"] == ("article_views" if field == "screenPageViews" else "landing_sessions")]
            result[label] = series(scoped, report, field)
        sessions = result["Organic article landing sessions"]
        engaged = result["Organic article engaged sessions"]
        result["GA4 organic engagement rate"] = {d: engaged[d] / v if v and engaged.get(d) is not None else None
                                                   for d, v in sessions.items()}
    # Legacy tagged_landing has manual UTM filters only. It lacks GA4 session
    # origin verification. Social outcomes come exclusively from commerce.
    if page is not None:
        from frontend.facebook_analytics import page_rows
        rows = page_rows(organic_page(page), "1900-01-01", "1900-01-01")
        scopes = {(r["page_id"], r["api_version"], r["reporting_offset"]) for r in rows}
        result[VIDEO] = (
            {str(r["day"]): r["value"] for r in rows} if len(scopes) == 1 else {})
    return result


def total(values, start, end):
    present = [values[d] for d in days(start, end) if d in values]
    return sum(present) if present and None not in present else None


def engagement_rate(values, start, end):
    sessions = values.get("Organic article landing sessions", {})
    engaged = values.get("Organic article engaged sessions", {})
    dates = [d for d in days(start, end) if d in sessions or d in engaged]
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


def lifetime_observations(data, end, latest=False):
    if data.get("organic_policy", POLICY_VERSION) != POLICY_VERSION:
        return []
    rows = list(data.get("lifetime_snapshots", data.get("snapshots", [])))
    if latest:
        rows.extend(data.get("latest_samples", []))
        if data.get("latest_lifetime"):
            rows.append(data["latest_lifetime"])
    by_time = {utc(r.get("observed_at")): r for r in rows if utc(r.get("observed_at"))
               and (latest or local_day(r["observed_at"]) <= end)}
    return [by_time[k] for k in sorted(by_time)]


def sync_fields(run, label="Social"):
    return {label + " last successful sync (UTC)": run.get("last_success_at"),
            label + " last attempted sync (UTC)": run.get("finished_at"),
            label + " last sync outcome": run.get("status", "No attempt recorded"),
            label + " last sync detail": run.get("message")}


def content_rows(items, details, start, end, errors, mode="Lifetime Performance", *, sources=(), latest=False):
    result = []
    runs = {r["source"]: r for r in sources}
    for item in items:
        data = details.get(item["id"], {})
        values = metrics([item], details)
        blog = item["source"] == "shopify"
        value = lambda label: total(values.get(label, {}), start, end)
        result.append({"Content": item["title"], "Content ID": item["id"],
                       "Platform ID": data.get("metadata", {}).get("external_id") or item.get("external_id"),
                       "Platform": next((k for k, v in PLATFORMS.items() if v == item["source"]), item["source"]),
                       "Content type": "Article" if blog else facebook_kind(item, data.get("metadata", {})),
                       "Publication date (UTC)": item.get("published_at"), "URL": item.get("url"),
                       IMPRESSIONS: value("Google organic search impressions") if blog else None, MEDIA: None,
                       "Visibility definition": "Google organic search impressions" if blog else "Period activity unavailable; lifetime observations in details",
                       REACH: None, "Likes / Reactions": None, "Comments": None, "Shares": None, "Saves": None,
                       "Total engagements": None, "Engagement rate": engagement_rate(values, start, end) if blog else None,
                       "Engaged website sessions": value("Organic article engaged sessions") if blog else None,
                       "Engagement rate definition": "GA4 organic engaged landing sessions / organic landing sessions" if blog else "Unavailable",
                       "Link clicks": value("Google organic search clicks") if blog else None,
                       "Website sessions": value("Organic article landing sessions") if blog else None,
                       "Conversions": None,
                       "Data status": "Error" if item["id"] in errors else "Partial" if any(
                           value(k) is not None for k in values) else "Unavailable"})
        row = result[-1]
        row["Performance scope"] = "Organic only"
        row["Reporting policy"] = POLICY_VERSION
        row["Publication date (Toronto)"] = str(local_day(item.get("published_at")) or "")
        row["Social measurement period"] = "Not applicable"
        row["Performance basis"] = "Selected Period Performance"
        if blog:
            row["Organic article views"] = value("Organic article views")
        row["Website reporting period"] = f"{start} to {end}"
        if item["source"] in {"instagram", "facebook"}:
            source = item["source"]
            discovery, insights = runs.get(source, {}), runs.get(source + "_insights", {})
            row["Source object"] = "Instagram media" if source == "instagram" else "Facebook Page post"
            row["Source metrics"] = ("Media Insights · views, likes, comments, total_interactions" if source == "instagram"
                                     else "Post Insights · post_media_view · is_from_ads=false")
            row.update(sync_fields(insights))
            row.update(sync_fields(discovery, "Discovery"))
            samples = lifetime_observations(data, end, latest)
            observed = samples[-1] if samples else {}
            if mode == "Lifetime Performance":
                lifetime_metrics(row, observed, samples)
                row["Post observation time zone"] = REPORT_ZONE.key
                row["Observation cutoff"] = "Latest available" if latest else f"Through {end}"
                row["Social measurement period"] = "Lifetime at observation"
                current = data.get("latest_lifetime") or {}
                newer = utc(current.get("observed_at"))
                if not latest and newer and (not observed or newer > utc(observed["observed_at"])):
                    row["Newer observation (UTC)"] = current["observed_at"]
                    if not observed:
                        row["Metric notes"] = "No observation by the cutoff. Choose Latest available for later measurements."
                attempt = utc(insights.get("finished_at"))
                displayed = utc(row.get("Observed at (UTC)"))
                if (displayed and attempt and attempt > displayed
                        and insights.get("status") in {"failed", "partial", "skipped"}):
                    row["Metric notes"] += " Older observation. Last sync was " + insights["status"] + "."
            else:
                if observed:
                    row["Visibility definition"] = "Period data unavailable; lifetime data available"
                row["Social measurement period"] = f"{start} to {end}"
                row["Metric notes"] = "No daily social metrics imported for individual posts."
                row["Link clicks status"] = "Not applicable" if source == "instagram" else NO_SPLIT
            if item["id"] in errors:
                row["Data status"] = "Error"
                row["Metric notes"] = "Content API request failed. See source status and retry."
            elif not observed and not data.get("latest_lifetime") and insights.get("status") == "failed":
                row["Metric notes"] = "Insights request failed. Check the Insights sync details."
    return result


IG_FIELDS = {MEDIA: "views", REACH: "reach", "Likes / Reactions": "likes",
             "Comments": "comments", "Shares": "shares", "Saves": "saved", "Total engagements": "total_interactions"}
FB_FIELDS = {MEDIA: FB_VIEW, "Unique media viewers": "post_total_media_view_unique",
             "Likes / Reactions": "reactions", "Comments": "comments", "Shares": "shares",
             "Post clicks": "post_clicks", "Link clicks": "link_clicks", "Outbound clicks": "outbound_clicks"}


def lifetime_metrics(row, observed, samples=()):
    """Project one observation before rates, comparisons, notes or exports."""
    instagram = row["Platform"] == "Instagram"
    source = "instagram" if instagram else "facebook"
    row["Performance basis"] = "Lifetime Performance"
    row["Observed at (UTC)"] = observed.get("observed_at")
    row["Graph API version"] = observed.get("api_version")
    raw = observed.get("metrics") or {}
    values = social_metrics(source, observed)
    verified = [(r, social_metrics(source, r)) for r in reversed(samples or [observed])]
    states = raw.get("availability") or {}
    diagnostics = raw.get("diagnostics") or {}
    mapping = dict(IG_FIELDS if instagram else FB_FIELDS)
    notes = []
    if instagram:
        row["Visibility definition"] = "Instagram organic media views (lifetime)"
        row["Engagement definition"] = "Instagram organic media interactions reported by Meta"
        row["Reach definition"] = "Organic reach unavailable"
        row["Link clicks status"] = "Not applicable"
        notes.append("Link clicks are not applicable to feed, carousel or Reel media.")
    else:
        row["Visibility definition"] = "Facebook organic media views (lifetime, non-ad segment)"
        row["Engagement definition"] = "Organic interactions unavailable"
        row["Reach definition"] = "Organic reach unavailable"
        row["Link clicks status"] = NO_SPLIT
        notes.append("Post saves and organic reach unavailable in this import.")
    if row["Content type"] == "reel":
        if not instagram:
            mapping["Reel plays"] = "fb_reels_total_plays"
        mapping["Reel watch time (seconds)"] = "ig_reels_video_view_total_time" if instagram else "post_video_view_time"
        mapping["Reel average watch time (seconds)"] = "ig_reels_avg_watch_time" if instagram else "post_video_avg_time_watched"

    stamps = {}
    for label, key in mapping.items():
        if key not in (IG_ORGANIC if instagram else {FB_VIEW}):
            continue
        seen = [(r, v[key]) for r, v in verified if key in v]
        row[label + " observed (UTC)"] = None
        if not seen:
            continue
        current, value = seen[0]
        stamp = current["observed_at"]
        # Keep a previously verified measurement after a failed field request.
        # An unsplit or explicitly untrusted replacement is never a success.
        if current is not observed:
            status = states.get(key)
            if status not in {"API request failure", "Rate limited", "Permission unavailable",
                              "Authentication failed", "Request timed out", "No data returned"}:
                continue
            notes.append(f"{label} uses an older observation from {stamp}. Latest request — {status}.")
            values[key] = value
        stamps[key] = (stamp, current.get("api_version"))
        row[label + " observed (UTC)"] = stamp
        if len(seen) > 1 and seen[1][0].get("api_version") == current.get("api_version") and value < seen[1][1]:
            notes.append(f"{label} decreased from {seen[1][1]} at {seen[1][0]['observed_at']} to {value}. Review this correction.")
    row["Snapshot time (UTC)"] = observed.get("observed_at")
    if stamps:
        times = sorted(set(v[0] for v in stamps.values()), key=utc)
        row["Observed at (UTC)"] = times[0] if len(times) == 1 else None
        row["First measurement (UTC)"], row["Last measurement (UTC)"] = times[0], times[-1]
    else:
        row["Observed at (UTC)"] = None
    excluded = []
    for label, key in mapping.items():
        row[label] = values.get(key)
        if row[label] is not None or not observed:
            continue
        state = states.get(key)
        reason = diagnostics.get(key) or state
        if key == FB_VIEW:
            reason = NO_SPLIT + (" · " + reason if reason and reason != "Reported" else "")
        elif not instagram or key not in IG_ORGANIC:
            excluded.append(label)
            if not reason or reason.startswith("Reported"):
                continue
        elif state == "No data returned":
            reason = "No data returned (may be delayed)"
        elif not reason or reason == "Reported":
            reason = "Organic scope unverified" if key in raw else "Not imported"
        notes.append(f"{label} — {reason}.")
    if excluded:
        notes.append(NO_SPLIT + " for " + ", ".join(excluded) + ".")
    views = row[MEDIA]
    if views is None and observed:
        row["Visibility definition"] = NO_SPLIT if not instagram else "Organic media views unavailable"
    row["Engagement rate definition"] = "Organic interactions / organic media views"
    if views and row["Total engagements"] is not None and stamps.get("views") == stamps.get("total_interactions"):
        row["Engagement rate"] = row["Total engagements"] / views
    elif views and row["Total engagements"] is not None:
        notes.append("Engagement rate unavailable because the measurements have different observation times.")
    elif views == 0:
        notes.append("Engagement rate requires positive organic views.")
    if not observed:
        notes = ["No lifetime observation imported. Check discovery and insights sync."]
    if observed and not stamps and observed.get("api_version") not in GRAPH_VERSIONS:
        notes.append("Unverified Graph API version.")
    row["Metric notes"] = " ".join(notes)
    row["Data status"] = ("Reported" if all(row[k] is not None for k in mapping) else
                          "Partial" if any(row[k] is not None for k in mapping) else "Unavailable")
