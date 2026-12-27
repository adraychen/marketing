"""Additional lifetime samples used only by the Overview publication cohort."""
from backend.organic_scope import GRAPH_VERSIONS, compatible, measurement, utc


def extra_samples(source, row):
    raw = row.get("metrics") or {}
    if (row.get("api_version") not in GRAPH_VERSIONS or not utc(row.get("observed_at"))
            or row.get("test") or row.get("platform", source) != source
            or row.get("period", "lifetime") != "lifetime" or raw.get("test") or raw.get("period", "lifetime") != "lifetime"):
        return {}
    states = raw.get("availability") or {}
    values = {}

    def collect(key, scope="combined", *, nested=None):
        state = states.get(key, "Reported")
        if state != "Reported" and not (key == "reactions" and state == "Reported via reactions by type"):
            return
        scopes = raw.get("metric_scopes") or {}
        explicit = scopes.get(key, raw.get("scope")) if isinstance(scopes, dict) else "invalid"
        if explicit not in (None, scope) and not (scope == "combined" and explicit == "mixed"):
            return
        if nested is not None:
            if measurement(nested):
                values.setdefault("link_clicks", nested)
        elif measurement(raw.get(key)):
            values[key] = raw[key]

    if source == "instagram":
        if raw.get("source") == "Instagram Graph API" and raw.get("object_type", "media") == "media":
            for key in ("total_likes","total_comments","total_views"):
                if raw.get("period")=="lifetime" and states.get(key)=="Reported":
                    collect(key,"mixed")
            for key in ("saved", "shares", "reach"):
                if compatible(row, key):
                    collect(key, "organic")
        return values

    # Older v26 Facebook snapshots omit source. Require their explicit reporting state.
    if (source != "facebook" or raw.get("source", "Facebook Graph API") != "Facebook Graph API"
            or raw.get("object_type", "post") != "post"):
        return {}
    for key in ("post_media_view", "post_total_media_view_unique", "reactions", "comments",
                "shares", "post_clicks", "link_clicks", "total_interactions"):
        if "source" in raw or key in states:
            collect(key)
    clicks = raw.get("post_clicks_by_type")
    if (isinstance(clicks, dict) and states.get("post_clicks_by_type") == "Reported"
            and measurement(clicks.get("link clicks"))):
        collect("post_clicks_by_type", nested=clicks["link clicks"])
    segments = raw.get("ad_segments") or {}
    if (raw.get("breakdown") == "is_from_ads" and isinstance(segments, dict)
            and segments.get("ad", raw.get("post_media_view_paid")) == raw.get("post_media_view_paid")):
        collect("post_media_view_paid", "paid")
    components = ("reactions", "comments", "shares")
    if all(k in values for k in components):
        values.setdefault("total_interactions", sum(values[k] for k in components))
    return values
