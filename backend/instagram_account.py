from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.connectors import instagram
from backend.connectors.content import ContentError, facebook_reader

PERIOD = {"views": "Views", "reach": "Accounts reached", "total_interactions": "Interactions",
          "profile_views": "Profile visits", "profile_links_taps": "Profile link taps",
          "website_clicks": "Website clicks"}


def report(client, page, identifier, token, version, start, end):
    identifier = identifier or instagram.account(client, page, token, version)
    url = f"https://graph.facebook.com/{version}/{identifier}"
    states = {}
    read = facebook_reader(client, token, states)
    profile = read(url, {"fields": "username,followers_count,media_count"}, "profile")
    if not profile.get("username"):
        raise ContentError("Instagram profile unavailable. " + states.get("profile", ""))
    observed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []

    def add(key, label, value, current=False):
        valid = type(value) is int and value >= 0
        rows.append({"Account": "@" + profile["username"], "Metric": label,
                     "Value": value if valid else None,
                     "Scope": "Current" if current else "Selected period (Pacific)",
                     "Start": None if current else start.isoformat(),
                     "End": None if current else end.isoformat(), "Observed UTC": observed,
                     "Status": "Reported" if valid else states.get(key, "Unavailable"),
                     "API metric": key})

    for key, label in (("followers_count", "Followers"), ("media_count", "Published media")):
        add(key, label, profile.get(key), True)
    # Request one total across the period. Adding daily reach would duplicate viewers.
    def midnight(day):
        return int(datetime.combine(day, time.min, ZoneInfo("America/Los_Angeles")).timestamp())

    for key, label in PERIOD.items():
        value = None
        if (end - start).days >= 30:
            states[key] = "Select up to 30 days"
        else:
            body = read(url + "/insights", {"metric": key, "period": "day", "metric_type": "total_value",
                        "since": midnight(start), "until": midnight(end + timedelta(days=1))}, key)
            for entry in body.get("data") or []:
                if entry.get("name") == key and entry.get("period") == "day":
                    value = (entry.get("total_value") or {}).get("value")
        add(key, label, value)
    return rows
