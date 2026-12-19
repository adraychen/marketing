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


def reserved(campaign, content=""):
    name = (campaign or "").casefold().strip()
    return (name == "okoo_organic" or name.startswith("okoo_organic_")
            or (content or "").casefold().startswith("okoo-post-"))


def test_tags(raw):
    return any(str(raw.get(k) or "").strip().casefold().startswith(("okoo_test", "okoo_owner", "okoo-debug"))
               for k in ("source", "campaign", "content", "term"))


def product_link(destination, platform, item_id, campaign=None, *, test=False):
    """One stable creative tag per platform, post, campaign and product URL."""
    import hashlib
    import re
    if platform not in ("Instagram", "Facebook"):
        raise ValueError("Choose a Facebook or Instagram post.")
    url = urlsplit(destination.strip())
    if (not re.fullmatch(r"/(?:[a-zA-Z-]+/)?(?:collections/[^/]+/)?products/[\w-]+/?", url.path)
            or any(c.isspace() for c in destination.strip())):
        raise ValueError("Choose a product page on okoostore.com.")
    params = parse_qsl(url.query, keep_blank_values=True)
    for key, value in params:
        if key.lower() == "utm_medium" and value.strip().lower() in PAID_MEDIA:
            raise ValueError("Use a clean product URL without paid tracking.")
    clean = urlunsplit(url._replace(query=urlencode([(k, v) for k, v in params if not k.lower().startswith("utm_")])))
    base = urlsplit(tracked_url(clean, platform, item_id))
    campaign = (campaign or "").strip()
    if campaign and not re.fullmatch(r"[a-z0-9_-]{1,64}", campaign):
        raise ValueError("Use a short campaign identifier with lowercase letters, digits, underscores or hyphens.")
    digest = hashlib.sha256(f"{platform}|{item_id}|{campaign}|{clean}".encode()).hexdigest()[:16]
    marker = "okoo_test" if test else "okoo_organic"
    content = ("okoo_test-" if test else "okoo-post-") + str(item_id) + "-" + digest
    tags = {"utm_campaign": marker + ("_" + campaign if campaign else ""), "utm_content": content}
    return urlunsplit(base._replace(query=urlencode([(k, tags.get(k, v)) for k, v in parse_qsl(base.query, keep_blank_values=True)])))

def paid_link(destination, network, campaign, ad):
    if not campaign or not ad:
        raise ValueError("Choose an ad with a campaign.")
    url = urlsplit(product_link(destination, network.title(), ad))
    params = [(k,v) for k,v in parse_qsl(url.query) if k in ("variant","discount")]
    params.extend(dict(utm_source=network.lower(),utm_medium="paid_social",utm_campaign=campaign,utm_content=ad).items())
    return urlunsplit(url._replace(query=urlencode(params),fragment=""))
