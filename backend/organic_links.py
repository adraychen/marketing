"""Stable tags for links shared from a particular catalog item."""
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CLICK_IDS = {"fbclid", "gclid", "msclkid", "ttclid", "gbraid", "wbraid", "dclid", "twclid", "li_fat_id"}
PAID_MEDIA = {"cpc", "ppc", "paid_social", "paid_search", "paid", "social_paid", "cpm", "display"}
SOURCES = {"Facebook": "facebook", "Instagram": "instagram", "Shopify Blog": "shopify"}


def tags(source, item_id):
    blog = source == "shopify"
    return ("shopify_blog" if blog else source, "content" if blog else "organic_social",
            "okoo_organic", str(item_id))


def tracked_url(destination, platform, item_id):
    url = urlsplit(destination.strip())
    if url.scheme != "https" or url.netloc.lower() not in {"okoostore.com", "www.okoostore.com"} or not item_id:
        raise ValueError("Choose an HTTPS page on okoostore.com.")
    params = parse_qsl(url.query, keep_blank_values=True)
    if any(k.lower() in CLICK_IDS for k, _ in params):
        raise ValueError("Use a store URL without an advertising click ID.")
    params = [(k, v) for k, v in params if not k.lower().startswith("utm_")]
    params.extend(zip(("utm_source", "utm_medium", "utm_campaign", "utm_content"),
                      tags(SOURCES[platform], item_id)))
    return urlunsplit(url._replace(query=urlencode(params)))
