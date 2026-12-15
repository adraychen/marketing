"""Period-level measurements never inherit the publication cohort's lifetime values."""
from datetime import datetime, timezone

from backend.organic_scope import (IMPRESSIONS, MEDIA, POLICY_VERSION, REACH, VIDEO,
                                   instagram_period, organic_page, utc)
from frontend.organic_data import (days, metrics, published, sync_fields,
                                   total, engagement_rate)
from frontend.organic_conversions import attach

SEARCH = "Google organic search impressions"
SESSIONS = "Organic article landing sessions"
CARD_SERIES = {VIDEO: VIDEO, IMPRESSIONS: SEARCH, "Google organic search clicks": "Google organic search clicks",
               "Organic article engaged sessions": "Organic article engaged sessions", SESSIONS: SESSIONS}


def platform_row(name, items, details, page, runs, start, end, commerce, errors, account=None):
    fb, ig, blog = name == "Facebook", name == "Instagram", name == "Shopify Blog"
    account = account or {}
    if ig:
        account = ({"error": account["error"]} if account.get("error") else
                   instagram_period(account.get("insights", []), start, end))
    series = metrics(items, details, page if fb else None)
    def value(label):
        return total(series.get(label, {}), start, end)
    count = published(items, runs, name, start, end)
    sources = {r["source"]: r for r in runs}
    row = {"Platform": name, "Content published": count, VIDEO: value(VIDEO),
           MEDIA: account.get("Views") if ig else None, IMPRESSIONS: value(SEARCH),
           REACH: account.get("Accounts reached") if ig else None,
           "Organic account interactions": account.get("Interactions") if ig else None,
           "Organic article engaged sessions": value("Organic article engaged sessions"),
           "Engagement rate": engagement_rate(series, start, end) if blog else None,
           "Google organic search clicks": value("Google organic search clicks"),
           SESSIONS: value(SESSIONS), "Website sessions": value(SESSIONS) if blog else None,
           "Conversions": None, "Reporting policy": POLICY_VERSION, "Performance scope": "Organic only",
           "Reporting period": f"{start} to {end}", "Publication dates": f"{start} to {end} (Toronto)",
           "Website reporting period": f"{start} to {end}",
           "Export generated (UTC)": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "Data status": "Error" if any(i["id"] in errors for i in items) or fb and "Facebook Page" in errors
                          else "Partial" if count is not None else "Unavailable"}
    if fb or ig:
        source = name.lower()
        row.update(sync_fields(sources.get(source + "_insights", {}), "Post insights"))
        row.update(sync_fields(sources.get(source, {}), "Discovery"))
        row["Social measurement period"] = f"{start} to {end} · selected period"
        row["Social scope"] = "Facebook Page" if fb else "Instagram account"
        if fb:
            row.update(sync_fields(sources.get("facebook_page_insights", {}), "Page insights"))
            records = [r for r in organic_page(page)["page"] if str(start) <= str(r["day"]) <= str(end)]
            times = [utc(r["collected_at"]) for r in records]
            scopes = {(r["page_id"], r["reporting_offset"], r["api_version"]) for r in records}
            reported = len({r["day"] for r in records})
            expected = len(days(start, end))
            row["Social coverage"] = (f"{reported}/{expected} days · " +
                ("Multiple reporting scopes" if len(scopes) > 1 else "Complete" if reported == expected
                 else "Partial" if reported else "Unknown"))
            row["Reporting UTC offset"] = next(iter(scopes))[1] if len(scopes) == 1 else None
            row["Graph API version"] = next(iter(scopes))[2] if len(scopes) == 1 else None
            row["Visibility definition"] = VIDEO
            row["Metric notes"] = ("Page plays reaching three seconds or nearly the whole video for shorter clips."
                                   if row[VIDEO] is not None else "No compatible organic Page video measurements.")
            if reported != expected:
                row["Metric notes"] += " Only reported dates are included."
            row["Social source metric"] = "page_video_views_organic · day"
            row["Social first observation (UTC)"] = min(times).isoformat() if times else None
            row["Social last observation (UTC)"] = max(times).isoformat() if times else None
        else:
            if account.get("error"):
                row["Data status"] = "Authentication failed" if "Authentication failed" in account["error"] else "Insights unavailable"
                if not items:
                    row["Content published"] = None
            available = any(row[k] is not None for k in (MEDIA, REACH, "Organic account interactions"))
            row["Social first observation (UTC)"] = account.get("observed_start") if available else None
            row["Social last observation (UTC)"] = account.get("observed_end") if available else None
            row["Account response time (UTC)"] = account.get("observed_end")
            row["Social coverage"] = "Explicit account segments only" if available else "Unavailable"
            row["Social source metric"] = "Account insights · media_product_type ORGANIC · Pacific dates"
            row["Visibility definition"] = MEDIA if row[MEDIA] is not None else "No separate account organic views"
            row["Metric notes"] = account.get("error") or ("Only explicit organic segments are included." if available
                else "No verified account organic breakdown. See lifetime post measurements separately.")
    attach(row, commerce)
    return row, series


def cohort_metadata(rows, end, latest):
    """Describe the separate social post table without summing it into Page activity."""
    times = [utc(r[k]) for r in rows for k in ("First measurement (UTC)", "Last measurement (UTC)") if r.get(k)]
    snapshots = [utc(r["Snapshot time (UTC)"]) for r in rows if r.get("Snapshot time (UTC)")]
    newer = [utc(r["Newer observation (UTC)"]) for r in rows if r.get("Newer observation (UTC)")]
    return {"Post observation mode": "Latest available" if latest else f"Through {end}",
            "Post lifetime coverage": f"{sum(bool(r.get('First measurement (UTC)')) for r in rows)}/{len(rows)} posts with verified metrics",
            "Post media views coverage": f"{sum(r.get(MEDIA) is not None for r in rows)}/{len(rows)} posts",
            "First verified post measurement (UTC)": min(times).isoformat() if times else None,
            "Last verified post measurement (UTC)": max(times).isoformat() if times else None,
            "First post snapshot (UTC)": min(snapshots).isoformat() if snapshots else None,
            "Last post snapshot (UTC)": max(snapshots).isoformat() if snapshots else None,
            "Newer post snapshot (UTC)": max(newer).isoformat() if newer else None}
