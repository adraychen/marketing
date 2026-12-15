"""Factual post reporting shared by the UI and exports."""
from urllib.parse import parse_qs, urlsplit

from backend.organic_scope import FB_VIEW, NO_SPLIT, social_metrics

LIMITATION = ("Website attribution requires a verified organic tag unique to this item. "
              "Shared destination traffic and unpartitioned Facebook totals are excluded.")
TRACKED_URL = ("https://okoostore.com/pages/black-friday-watches?utm_source=facebook&"
               "utm_medium=organic_social&utm_campaign=black_friday_2026&utm_content=preview_post")


def post_report(details, kind):
    latest = max(details.get("snapshots", []), key=lambda r: str(r["observed_at"]), default={})
    values = social_metrics("facebook", latest)
    raw = latest.get("metrics") or {}
    reason = (raw.get("diagnostics") or {}).get(FB_VIEW) or NO_SPLIT
    metrics = [{"group": "Facebook visibility", "metric": FB_VIEW, "value": values.get(FB_VIEW),
                "source": "Facebook Graph API · non-ad segment", "period": "Lifetime at observation",
                "observed_at": latest.get("observed_at"),
                "availability": "Reported" if FB_VIEW in values else reason}]
    diagnostics = []
    for url in details.get("metadata", {}).get("links", []):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            continue
        query = parse_qs(parts.query)
        tagged = all(query.get(key, [""])[0] for key in
                     ("utm_source", "utm_medium", "utm_campaign", "utm_content"))
        diagnostics.append({"destination": parts._replace(query="", fragment="").geturl(),
                            "diagnostic": "Tag present; uniqueness and collected attribution must be verified." if tagged else
                            "Post-specific attribution unavailable: destination URL lacks unique UTM tagging.",
                            "suggested_future_url": TRACKED_URL if parts.hostname == "okoostore.com" and
                            parts.path.rstrip("/") == "/pages/black-friday-watches" else None})
    return metrics, diagnostics, []
