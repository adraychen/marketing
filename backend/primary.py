"""Shared reader-facing projection. Raw technical observations remain intact."""
from backend import audience_response as ar
from backend.organic_scope import MEDIA

SOCIAL = ("Facebook", "Instagram")
HELP = {
    "Interactions": "Total reactions or likes and comments, including organic and paid activity. Shares and saves are excluded.",
    "Engagement Rate": "Interactions divided by compatible total views. Shares and saves are excluded.",
    "Viewers": "Estimated distinct accounts that viewed the content, including organic and paid distribution.",
    "All-Surface Views": "Includes Instagram organic and advertising views and may include additional Facebook distribution.",
}
COMMON = {MEDIA:"Organic Views", "Organic views":"Organic Views", "API organic views":"Organic Views",
          "Selected organic views":"Organic Views", "Published":"Published content"}
FB = {"Combined reactions":"Reactions", "Combined comments":"Comments", ar.VIEWERS:"Viewers",
      "Combined views":"Combined Views", "API combined views":"Combined Views",
      "Paid views":"Paid Views", "API paid views":"Paid Views","Selected paid views":"Paid Views",
      ar.FB_COUNT:"Interactions", ar.FB_RATE:"Engagement Rate"}
IG = {ar.LIKES:"Likes", ar.COMMENTS:"Comments", ar.IG_VIEWS:"All-Surface Views",
      ar.IG_COUNT:"Interactions", ar.IG_RATE:"Engagement Rate"}


def supported(key):
    return not any(word in key.lower() for word in (
        "share","save","reach","interaction","engagement","reaction","comment","like",
        "social total","viewer","csv ","completion %","metric notes","visibility definition",
        "performance scope","social coverage","scope unknown","organic account", "unsplit", "organic rate", "rate by", "rate via", "combined rate", "calculated rate",
        "organic impressions","source metrics","organic-only", "selected combined", "source object"))


def row(raw):
    platform = raw.get("Platform")
    if platform not in SOCIAL:
        return raw
    fb = platform == "Facebook"
    names = {**COMMON, **(FB if fb else IG)}
    out = {}
    for key,value in raw.items():
        if key.startswith("Original · "):
            field = key.split(" · ",1)[1]
            projection = row({"Platform":platform,field:value})
            out.update({"Original · "+k:v for k,v in projection.items() if k!="Platform"})
            continue
        if key.startswith("Selected period · "):
            continue  # distribution tables are lifetime
        if key in ("Matched interactions","Publication Viewers coverage"):
            out[key] = value
            continue
        if not fb and any(x in key.lower() for x in ("paid view","paid source","paid utc","combined view","combined reaction","combined comment")):
            continue
        if fb and key.startswith(("IG ", "Instagram", "All surfaces")):
            continue
        base = key.removeprefix("Median ")
        for suffix in (" coverage"," UTC"," n"," daily coverage",""):
            if not base.endswith(suffix):
                continue
            field = base.removesuffix(suffix)
            if field in names:
                label = ("Median " if base!=key else "") + names[field] + suffix
                if value is not None or label not in out:
                    out[label] = value
                break
        else:
            if supported(key) and not key.startswith(("Instagram-only", "Discovery ", "Post insights ", "Reporting policy","Full caption")):
                out[key] = value
    for source,label in (("Selected organic views","Organic Views"),("Selected paid views","Paid Views")):
        if source in raw and (fb or label=="Organic Views"):
            out[label] = raw[source]
    return out


def rows(records):
    projected = [row(r) for r in records]
    # Keep temporarily unavailable core measurements. Omit empty optional
    # format-specific fields and unrelated cross-channel placeholders.
    optional = {"Organic article engaged sessions","Organic article landing sessions",
                "Post clicks","Link clicks","Website sessions","Conversions","Organic link CTR",
                "Organic messaging conversations","Qualified leads","Newsletter sign-ups","New customers",
                "Reel plays","Reel watch time (seconds)","Reel average watch time (seconds)",
                "Follower views","Non-follower views","Organic video 3s views","Paid video 3s views",
                "Video 3s views","Video 60s views","Video total (ms)","Video average (ms)",
                "Google organic search clicks","Organic media views observed (UTC)","Outbound clicks"}
    empty = optional - {k for r in projected for k,v in r.items() if v is not None}
    return [{k:v for k,v in r.items() if k not in empty} for r in projected]


def numbers(record):
    return {k:v for k,v in row(record).items() if type(v) in (float,int)}


def summary(suite):
    result = []
    for raw in suite.get("Publication views",[]):
        platform = raw["Platform"]
        response = next((r for r in suite.get("Audience response",[]) if r["Platform"]==platform),{})
        item = row({**raw,**response})
        published, reels = raw.get("Published"),raw.get("Published reels")
        if published is not None and reels is not None:
            item["Published posts"] = published - reels
        result.append(item)
    return result
