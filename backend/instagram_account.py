from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.connectors import instagram
from backend.connectors.content import ContentError, facebook_reader

PERIOD = {"views": "Views", "reach": "Accounts reached", "total_interactions": "Interactions",
          "profile_links_taps": "Profile link taps"}


def attribution(total):
    # Media products are not mutually exclusive audiences. Never sum reach
    # or infer organic activity by subtracting ads from a different metric.
    products = {}
    for group in total.get("breakdowns") or []:
        if group.get("dimension_keys") != ["media_product_type"]:
            continue
        for result in group.get("results") or []:
            dims, value = result.get("dimension_values") or [], result.get("value")
            if len(dims) == 1 and type(value) is int and value >= 0:
                products[dims[0]] = value if dims[0] not in products else None
    return {"Paid": products.get("AD"), "Organic": products.get("ORGANIC"),
            "Media breakdown": ", ".join(f"{k} {v}" for k, v in products.items()) or None}


def report(client, page, identifier, token, version, start, end):
    identifier = identifier or instagram.account(client, page, token, version)
    url = f"https://graph.facebook.com/{version}/{identifier}"
    states = {}
    read = facebook_reader(client, token, states)
    profile = read(url, {"fields": "username,followers_count,media_count"}, "profile")
    if not profile.get("username"):
        raise ContentError("Instagram profile unavailable. " + states.get("profile", ""))
    rows = []

    def add(key, label, value, current=False):
        valid = type(value) is int and value >= 0
        rows.append({"Account": "@" + profile["username"], "Metric": label,
                     "Value": value if valid else None,
                     "Scope": "Current" if current else "Selected period (Pacific)",
                     "Start": None if current else start.isoformat(),
                     "End": None if current else end.isoformat(),
                     "Observed UTC": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "Status": "Reported" if valid else states.get(key, "Unavailable"),
                     "API metric": key, "Graph API version": version,
                     "Distribution breakdown": None})

    for key, label in (("followers_count", "Followers"), ("media_count", "Published media")):
        add(key, label, profile.get(key), True)
    # Request one total across the period. Adding daily reach would duplicate viewers.
    def midnight(day):
        return int(datetime.combine(day, time.min, ZoneInfo("America/Los_Angeles")).timestamp())

    for key, label in PERIOD.items():
        value = None
        total = {}
        if (end - start).days >= 30:
            states[key] = "Select up to 30 days"
        else:
            params = {"metric": key, "period": "day", "metric_type": "total_value",
                      "since": midnight(start), "until": midnight(end + timedelta(days=1))}
            body = {}
            if key in ("views", "reach", "total_interactions"):
                body = read(url + "/insights", dict(params, breakdown="media_product_type"), key)
            if not body.get("data"):
                body = read(url + "/insights", params, key)
            for entry in body.get("data") or []:
                if entry.get("name") == key and entry.get("period") == "day":
                    total = entry.get("total_value") or {}
                    value = total.get("value")
        add(key, label, value)
        split = attribution(total)
        if split["Media breakdown"]:
            rows[-1]["Distribution breakdown"] = "media_product_type"
        rows[-1].update(split)
        rows[-1]["Attribution"] = ("Unavailable" if rows[-1]["Value"] is None else
                                  "Paid covers total" if value and split["Paid"] == value else
                                  "See breakdown" if split["Media breakdown"] else "Unattributed")
    # Keep the prior labels without requesting unsupported account metrics.
    for key, label in (("profile_views", "Profile visits"), ("website_clicks", "Website clicks")):
        states[key] = "Unsupported account metric"
        add(key, label, None)
        rows[-1].update(attribution({}), Attribution="Unavailable")
    return rows
