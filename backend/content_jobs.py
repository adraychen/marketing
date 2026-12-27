import argparse
import os
import re
from datetime import datetime, timedelta
from uuid import UUID
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from psycopg2.extras import Json

from backend import commerce, meta_ads, content_repository as repo
from backend.connectors.meta_ads import MetaAdsError
from psycopg2.errors import UndefinedTable, UndefinedColumn
from backend.facebook_analytics import collect_page_metrics, unsupported_page_metrics, write_page_metrics
from backend.config import MODE
from backend.connectors.content import (
    NO_NON_AD_BUCKET, ContentError, analytics_reports, count_value, facebook_metrics, facebook_posts,
    facebook_video_reference, inspect_article,
    response_data, search_article_url, search_property_sample, search_reports, shopify_articles, shopify_token,
)
from backend.repositories import database

SOURCE_ERRORS = (ContentError, httpx.HTTPError, KeyError, TypeError, ValueError)


def environment(name, default=""):
    return os.getenv(name, default).strip()


def finish(org, source, status, records=0, message=None):
    repo.sync_status(org, source, status, records, message)
    print(f"{source}: {status}, {records} records." + (f" {message}" if message else ""), flush=True)
    return status in {"failed", "partial"}


def message(exc):
    return str(exc) if isinstance(exc, ContentError) else "Source request or response failed. Check source configuration."


def discovery(client, org, source, account, token, fetch):
    if not account or not token:
        return finish(org, source, "skipped", message=("Check CONTENT_META_PAGE_ID and CONTENT_META_PAGE_ACCESS_TOKEN."
                      if source == "facebook" else "Check CONTENT_SHOPIFY_SHOP and CONTENT_SHOPIFY_ACCESS_TOKEN or CONTENT_SHOPIFY_CLIENT_ID and CONTENT_SHOPIFY_CLIENT_SECRET."))
    try:
        rows = list(fetch(client, account, token))
        with database() as cur:
            repo.write_items(cur, org, source, account, rows)
    except SOURCE_ERRORS as exc:
        return finish(org, source, "failed", message=message(exc))
    return finish(org, source, "succeeded", len(rows))


def latest_day(cur, org, item_id, source_account, report):
    cur.execute("""
        select max(day) as day from marketing_content_daily_metrics
        where organization_id=%s and item_id=%s and source_account=%s and report=%s
    """, (org, item_id, source_account, report))
    return cur.fetchone()["day"]


def report_items(client, org, source, source_account, shop, backfill_days, force):
    if not source_account or not shop:
        return finish(org, source, "skipped", message="Source property or Shopify account is missing.")
    is_ga4 = source in ("ga4", "ga4_traffic")
    if is_ga4:
        if not re.fullmatch(r"[0-9]+", source_account):
            return finish(org, source, "failed", message="Set GA4_PROPERTY_ID to a numeric property ID.")
        timezone = environment("CONTENT_GA4_TIMEZONE", "America/Toronto")
        refresh_days, lag = 14, 1
        reports = ["ga4_traffic"] if source == "ga4_traffic" else ["ga4_views", "ga4_landing", "ga4_facebook"]
    else:
        timezone = "America/Los_Angeles"
        refresh_days, lag = 7, 3
        reports = ["gsc_page", "gsc_query"]

    end = datetime.now(ZoneInfo(timezone)).date() - timedelta(days=lag)
    with database() as cur:
        articles = repo.read_items(cur, org, "shopify", shop)
    if not articles:
        return finish(org, source, "skipped", message="Discover published Shopify articles first.")
    records, failures, successful, first_error = 0, 0, 0, None
    for article in articles:
        try:
            with database() as cur:
                latest = latest_day(cur, org, article["id"], source_account, reports[0])
                utms = repo.article_utms(cur, org, article["id"]) if source == "ga4" else []
            if (source == "ga4" and repo.url_key(article["url"])[1] == repo.PILOT_PATH
                    and repo.PILOT_UTM not in utms):
                utms.append(repo.PILOT_UTM)
            earliest = end - timedelta(days=backfill_days - 1)
            if latest and not force:
                earliest = min(end - timedelta(days=refresh_days - 1), latest + timedelta(days=1))
            publication = article["published_at"].astimezone(ZoneInfo(timezone)).date()
            start = max(publication - timedelta(days=7 if is_ga4 else 0), earliest)
            if start > end:
                continue
            if is_ga4:
                rows = list(analytics_reports(client, source_account, article["url"], start, end, utms, kinds=reports))
            else:
                data = article["data"]
                google_url = (data.get("indexing") or {}).get("googleCanonical")
                declared_url = search_article_url(source_account, article["url"], data.get("canonical_url"))
                url = search_article_url(source_account, declared_url, google_url)
                rows = list(search_reports(client, source_account, url, start, end))
            with database() as cur:
                repo.write_daily(cur, org, article["id"], source_account, reports, start, end, rows)
            records += len(rows)
            successful += 1
        except SOURCE_ERRORS as exc:
            failures += 1
            first_error = first_error or message(exc)
    status = "succeeded" if not failures else "partial" if successful else "failed"
    if status == "succeeded" and not successful:
        return finish(org, source, "skipped", message=f"Data not yet available. No eligible article dates through {end}.")
    if status == "succeeded" and not records:
        first_error = f"No matching rows for {successful} articles through {end} ({timezone})."
    return finish(org, source, status, records, first_error)


def organic_destinations(client, org, page, property_id, storefront, days):
    """Refresh destination context; never assign this traffic to an individual post."""
    source = "ga4_organic_destinations"
    if not page or not re.fullmatch(r"[0-9]+", property_id or ""):
        return finish(org, source, "skipped", message="Check CONTENT_META_PAGE_ID and CONTENT_GA4_PROPERTY_ID.")
    end = datetime.now(ZoneInfo(environment("CONTENT_GA4_TIMEZONE", "America/Toronto"))).date() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    with database() as cur:
        posts = repo.read_items(cur, org, "facebook", page)
    cache, records, failures = {}, 0, 0
    for post in posts:
        try:
            rows = []
            paths = {urlsplit(url).path for url in post["data"].get("links", [])
                     if urlsplit(url).scheme in ("https", "http")
                     and urlsplit(url).hostname == urlsplit(storefront).hostname}
            for path in sorted(paths):
                if path not in cache:
                    cache[path] = list(analytics_reports(client, property_id, storefront.rstrip("/") + path,
                                                       start, end, [], destination_page=True))
                rows.extend(cache[path])
            with database() as cur:
                repo.write_daily(cur, org, post["id"], property_id, ["ga4_traffic"], start, end, rows)
            records += len(rows)
        except SOURCE_ERRORS:
            failures += 1
    return finish(org, source, "partial" if failures and records else "failed" if failures else "succeeded",
                  records, "Some destination requests failed; previous data retained." if failures else None)


def article_indexing(client, org, site, shop):
    source = "search_console_inspection"
    if not site or not shop:
        finish(org, source, "skipped", message="Source property or Shopify account is missing.")
        return
    with database() as cur:
        articles = repo.read_items(cur, org, "shopify", shop)
    verified, unavailable = 0, set()
    for article in articles:
        result = inspect_article(client, site, article["url"])
        verified += result["status"] in ("Indexed", "Not indexed")
        if result["status"] not in ("Indexed", "Not indexed"):
            unavailable.add(result["status"])
        with database() as cur:
            cur.execute("""
                update marketing_content_items
                set data = jsonb_set(data, '{indexing}', %s, true)
                where organization_id=%s and id=%s
            """, (Json(result), org, article["id"]))
    status = "skipped" if not articles else "succeeded" if not unavailable else "partial" if verified else "failed"
    detail = ", ".join(sorted(unavailable)) if unavailable else "No articles discovered." if not articles else None
    finish(org, source, status, verified, detail)


def post_insights(client, org, page, token, version):
    if not page or not token or not version:
        return finish(org, "facebook_insights", "skipped", message="Check CONTENT_META_PAGE_ID, CONTENT_META_PAGE_ACCESS_TOKEN and CONTENT_META_API_VERSION.")
    today = datetime.now(ZoneInfo(environment("CONTENT_SNAPSHOT_TIMEZONE", "America/Toronto"))).date()
    with database() as cur:
        repo.metric_cooldown(client,cur,org,"facebook",page,version)
        posts = repo.read_items(cur, org, "facebook", page)
    if not posts:
        return finish(org, "facebook_insights", "skipped", message="No published posts discovered.")
    records, failures, first_error = 0, 0, None
    restricted_fields = set()
    missing_breakdowns = 0
    missing_paid = 0
    comments = shares = totals = 0
    for post in posts:
        try:
            availability, diagnostics = {}, {}
            kind, permalink_id = facebook_video_reference(post["url"])
            metrics = facebook_metrics(client, post["external_id"], token, version,
                                       availability=availability, diagnostics=diagnostics,
                                       video_id=post["data"].get("video_id") or permalink_id,
                                       content_type=kind or post["data"].get("content_type"))
            comments += "comments" in metrics
            shares += "shares" in metrics
            totals += "social_interactions" in metrics
            optional_restrictions = {
                key for key in ("reactions", "comments")
                if metrics and availability.get(key) == "Permission unavailable"
            }
            restricted_fields.update(optional_restrictions)
            errors = {"Authentication failed", "Permission unavailable", "API request failure", "Rate limited"} & {
                state for key, state in availability.items()
                if key not in metrics and key not in optional_restrictions
            }
            split_state = availability.get("post_media_view_organic")
            if "post_media_view_organic" in metrics and "post_media_view_paid" not in metrics:
                missing_paid += 1
            if errors or not metrics:
                failures += 1
                first_error = first_error or next((diagnostics.get(k, v) for k, v in availability.items()
                                                   if v in errors and k not in optional_restrictions),
                                                  "No post metrics returned. Check post access or retry.")
            elif "post_media_view_organic" not in metrics:
                if split_state == NO_NON_AD_BUCKET and count_value(metrics.get("post_media_view")):
                    # Both requests completed. The total is diagnostic only.
                    missing_breakdowns += 1
                else:
                    failures += 1
                    first_error = first_error or diagnostics.get("post_media_view_organic") or (
                        "Facebook did not return a usable post views response.")
            # A failed import must not become the latest lifetime measurement.
            if metrics:
                with database() as cur:
                    repo.write_snapshot(cur, org, post["id"], today, version,
                                        {**metrics, "availability": availability, "diagnostics": diagnostics,
                                         "source": "Facebook Graph API", "period": "lifetime", "object_type": "post"})
                records += 1
            if "Rate limited" in errors or "Authentication failed" in errors:
                break
        except SOURCE_ERRORS as exc:
            failures += 1
            first_error = first_error or message(exc)
    status = "failed" if not records else "partial" if failures or missing_breakdowns or missing_paid else "succeeded"
    messages = [first_error] if first_error else []
    if records and totals < records:
        status = "partial"
        messages.append(f"Social coverage across {records} readings · comments {comments}, shares {shares}, complete totals {totals}.")
    if missing_paid:
        messages.append(f"Paid bucket unavailable on {missing_paid} posts with organic readings.")
    if missing_breakdowns:
        messages.append(f"Organic breakdown unavailable for {missing_breakdowns} of {records} imported posts.")
    if restricted_fields:
        fields = ", ".join(sorted(restricted_fields))
        messages.append(f"Permission unavailable for optional fields: {fields}.")
    # Keep coverage partial in the dashboard, independently of the process exit.
    finish(org, "facebook_insights", status, records, " ".join(messages) or None)
    return bool(failures)


def page_insights(client, org, page, token, version, days):
    source = "facebook_page_insights"
    if not page or not token:
        return finish(org, source, "skipped", message="Check CONTENT_META_PAGE_ID, CONTENT_META_PAGE_ACCESS_TOKEN and CONTENT_META_API_VERSION.")
    today = datetime.now(ZoneInfo(environment("CONTENT_SNAPSHOT_TIMEZONE", "America/Toronto"))).date()
    end = datetime.now(ZoneInfo("America/Los_Angeles")).date() - timedelta(days=1)
    skip = unsupported_page_metrics(org, page, version)
    rows = collect_page_metrics(client, page, token, version, end - timedelta(days=days - 1), end, today, skip=skip)
    write_page_metrics(org, page, version, rows)
    count = sum(row[2] != "status" for row in rows)
    errors = {"Authentication failed", "Permission unavailable", "API request failure", "Rate limited"}
    failures = {row[-1] for row in rows} & errors
    status = ("partial" if count else "failed") if failures else "succeeded"
    return finish(org, source, status, count, ", ".join(sorted(failures)) or None)


def diagnose(client, org, shop, page, token, version):
    site = environment("CONTENT_GSC_SITE")
    property_id = environment("CONTENT_GA4_PROPERTY_ID")
    print("Content visibility diagnostics (read-only)", flush=True)
    with database() as cur:
        articles = repo.read_items(cur, org, "shopify", shop) if shop else []
        posts = repo.read_items(cur, org, "facebook", page) if page else []
        cur.execute("""
            select exists (
                select 1 from pg_constraint
                where conrelid = 'public.marketing_content_daily_metrics'::regclass
                  and pg_get_constraintdef(oid) like %s
            ) as ready
        """, ("%ga4_traffic%",))
        print(f"Content visibility migration accepts GA4 traffic rows: {cur.fetchone()['ready']}", flush=True)
    search_end = datetime.now(ZoneInfo("America/Los_Angeles")).date() - timedelta(days=3)
    search_start = search_end - timedelta(days=89)
    if site:
        try:
            sample = search_property_sample(client, site, search_start, search_end)
            if sample:
                print(f"Search Console property sample ({search_start} to {search_end}): "
                      f"{sample['keys'][0]}, {sample['impressions']} impressions, {sample['clicks']} clicks")
            else:
                print(f"Search Console property sample ({search_start} to {search_end}): no finalized page rows")
        except SOURCE_ERRORS as exc:
            print(f"Search Console property sample: {message(exc)}")
    else:
        print("Search Console: property not configured.")
    for article in articles:
        url = article["url"]
        if site:
            inspection = inspect_article(client, site, url)
            print(f"URL Inspection {url}: {inspection['status']} "
                  f"(HTTP {inspection.get('http_status', 'not reported')})")
            declared = search_article_url(site, url, article["data"].get("canonical_url"))
            canonical = search_article_url(site, declared, inspection.get("googleCanonical"))
            try:
                rows = list(search_reports(client, site, canonical, search_start, search_end))
                print(f"Search Analytics {canonical} through {search_end}: "
                      f"{sum(row['report'] == 'gsc_page' for row in rows)} page rows, "
                      f"{sum(row['report'] == 'gsc_query' for row in rows)} query rows")
            except SOURCE_ERRORS as exc:
                print(f"Search Analytics {canonical}: {message(exc)}")
        if property_id.isascii() and property_id.isdecimal():
            end = datetime.now(ZoneInfo(environment("CONTENT_GA4_TIMEZONE", "America/Toronto"))).date() - timedelta(days=1)
            try:
                rows = list(analytics_reports(client, property_id, url, end - timedelta(days=29), end, [],
                                              kinds={"ga4_views", "ga4_traffic"}))
                scopes = [row["report"] if not row["segment"] else row["segment"] for row in rows]
                print(f"GA4 {url}: {scopes.count('ga4_views')} daily readership rows, "
                      f"{sum('article_views' in scope for scope in scopes)} page-view source rows, "
                      f"{sum('landing_sessions' in scope for scope in scopes)} landing-session source rows")
            except SOURCE_ERRORS as exc:
                print(f"GA4 {url}: {message(exc)}")
    if page and token:
        try:
            identity = response_data(client.get(f"https://graph.facebook.com/{version}/me",
                                               headers={"Authorization": f"Bearer {token}"}, params={"fields": "id"}))
            print(f"Facebook token resolves to configured Page: {identity.get('id') == page}")
        except SOURCE_ERRORS as exc:
            print(f"Facebook Page identity check: {message(exc)}")
        today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
        rows = collect_page_metrics(client, page, token, version, today - timedelta(days=7),
                                    today - timedelta(days=1), today)
        print("Facebook Page metric availability:", {row[0]: row[-1] for row in rows if row[2] == "status"})
        for post in posts:
            kind, permalink_id = facebook_video_reference(post["url"])
            availability, diagnostics = {}, {}
            metrics = facebook_metrics(client, post["external_id"], token, version, availability=availability,
                                       diagnostics=diagnostics,
                                       video_id=post["data"].get("video_id") or permalink_id,
                                       content_type=kind or post["data"].get("content_type"))
            print(f"Facebook {post['external_id']} ({kind or post['data'].get('content_type', 'unknown')}): "
                  f"returned {', '.join(sorted(metrics)) or 'no metrics'}; availability {availability}; issues {diagnostics}")
    else:
        print("Facebook: Page ID or token not configured.")
    if environment("META_ADS_ORGANIZATION_ID") == org:
        from backend.connectors.meta_ads import Reader, configuration
        try:
            config = configuration(org)
            if config:
                account = Reader(client,config).get(f"act_{config['account_id']}",{"fields":"account_id,name,currency,timezone_name"})
                print(f"Meta paid account access verified: {account.get('account_id') == config['account_id']}")
                print("Meta paid token expiry:",config['token_expires_at'] or 'Unknown (check Meta debugger)')
            else:
                print("Meta paid: configuration incomplete.")
        except (MetaAdsError,httpx.HTTPError,KeyError,TypeError,ValueError) as exc:
            print("Meta paid:",str(exc) if isinstance(exc,MetaAdsError) else "Account access check failed.")
    return 0


def commerce_sync(client, org, shop, token, client_id, client_secret, days):
    failed = False
    if not environment("COMMERCE_SYNC_ENABLED").lower() in {"1", "true", "yes"}:
        for source in ("shopify_orders", "ga4_store"):
            finish(org, source, "skipped", message="COMMERCE_SYNC_ENABLED is off on this service. Check worker settings.")
        return False
    for source in ("shopify_orders", "ga4_store"):
        try:
            if source == "shopify_orders":
                if not shop or not (token or client_id and client_secret):
                    failed |= finish(org, source, "skipped", message="Check CONTENT_SHOPIFY_SHOP, CONTENT_SHOPIFY_ACCESS_TOKEN or CONTENT_SHOPIFY_CLIENT_ID and CONTENT_SHOPIFY_CLIENT_SECRET.")
                    continue
                credential = token or shopify_token(client, shop, client_id, client_secret)
                count = commerce.import_orders(client, org, shop, credential, days,
                                              detailed=environment("CAMPAIGN_EVALUATION_ENABLED").lower() in {"1", "true", "yes"})
            else:
                prop = environment("CONTENT_GA4_PROPERTY_ID")
                if not re.fullmatch(r"[0-9]+", prop):
                    failed |= finish(org, source, "skipped", message="Check CONTENT_GA4_PROPERTY_ID.")
                    continue
                detailed = environment("CAMPAIGN_EVALUATION_ENABLED").lower() in {"1", "true", "yes"}
                try:
                    count = commerce.import_sessions(client, org, prop, environment("CONTENT_GA4_TIMEZONE", "America/Toronto"), days,
                                                    detailed=detailed)
                    if detailed:
                        finish(org, 'ga4_landing', 'succeeded', count)
                except ContentError as exc:
                    if detailed:
                        failed |= finish(org, 'ga4_landing', 'failed', message=message(exc))
                    if not detailed or 'INVALID_ARGUMENT' not in str(exc):
                        raise
                    # Only retry when the richer dimensions are rejected. Preserve established storewide reporting.
                    count = commerce.import_sessions(client, org, prop, environment("CONTENT_GA4_TIMEZONE", "America/Toronto"), days)
            finish(org, source, "succeeded", count)
            if source == "shopify_orders":
                from backend.order_attribution import sync
                try:
                    matched, ok = sync(client, org, shop, credential)
                except Exception:
                    finish(org, "shopify_attribution", "failed", message="Attribution unavailable. Orders retained.")
                else:
                    finish(org, "shopify_attribution", "succeeded" if ok else "partial", matched)
        except (UndefinedTable, UndefinedColumn):
            failed |= finish(org, source, "failed", message="Apply the commerce and campaign evaluation migrations before enabling their sync flags.")
        except SOURCE_ERRORS as exc:
            failed |= finish(org, source, "failed", message=message(exc))
    if environment("CAMPAIGN_EVALUATION_ENABLED").lower() in {"1", "true", "yes"}:
        try:
            from backend.evaluation_data import import_products
            if not shop or not (token or client_id and client_secret):
                raise ContentError('Shopify product credentials are missing.')
            credential = token or shopify_token(client, shop, client_id, client_secret)
            count = import_products(client, org, shop, credential)
            finish(org, 'shopify_products', 'succeeded', count)
        except UndefinedTable:
            failed |= finish(org, 'shopify_products', 'failed', message='Apply the campaign evaluation migration.')
        except SOURCE_ERRORS as exc:
            failed |= finish(org, 'shopify_products', 'failed', message=message(exc))
    return failed


def main(argv=None, platforms=None):
    parser = argparse.ArgumentParser(description="Discover and refresh content marketing data.")
    parser.add_argument("--backfill", action="store_true", help="Refresh the entire configured lookback window.")
    parser.add_argument("--diagnose", action="store_true", help="Probe configured content sources without writing data.")
    parser.add_argument("--diagnose-meta", action="store_true", help="Probe all paid Meta request field sets, read-only, without a database connection.")
    args = parser.parse_args(argv)
    selected = set(platforms or ("shopify", "facebook", "instagram", "meta", "chatgpt", "reddit"))
    try:
        org = str(UUID(environment("CONTENT_ORGANIZATION_ID")))
        days = int(environment("CONTENT_BACKFILL_DAYS", "90"))
        if MODE != "live" or not 14 <= days <= 365:
            raise ValueError
    except ValueError:
        parser.exit(2, "Set live mode, a valid CONTENT_ORGANIZATION_ID and a 14–365 day backfill window.\n")

    if args.diagnose_meta:
        from backend.connectors.meta_ads import configuration, diagnose as diagnose_paid
        try:
            config = configuration(org)
            if not config:
                parser.exit(2,"Configure META_ADS_ORGANIZATION_ID, META_ADS_ACCOUNT_ID and META_ADS_ACCESS_TOKEN.\n")
            with httpx.Client(timeout=30,follow_redirects=False) as client:
                results = diagnose_paid(client,config)
            for row in results:
                print(f"meta_ads/{row['request']}: {row['status']}. "
                      + (row.get("details") or f"{row['records']} records."),flush=True)
            return int(any(row['status']=='failed' for row in results))
        except (MetaAdsError,httpx.HTTPError,ValueError) as exc:
            print(str(exc) if isinstance(exc,MetaAdsError) else "Meta paid diagnostic request failed; no data was changed.",flush=True)
            return 1

    shop = environment("CONTENT_SHOPIFY_SHOP")
    storefront = environment("CONTENT_STOREFRONT_URL", "https://okoostore.com")
    blog = environment("CONTENT_SHOPIFY_BLOG", "journal")
    page = environment("CONTENT_META_PAGE_ID")
    version = environment("CONTENT_META_API_VERSION", "v26.0")
    if shop and not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop):
        parser.exit(2, "Set CONTENT_SHOPIFY_SHOP to a myshopify.com hostname.\n")
    if page and not re.fullmatch(r"[0-9]+", page):
        parser.exit(2, "Set CONTENT_META_PAGE_ID to a numeric Page ID.\n")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+", version):
        parser.exit(2, "Set CONTENT_META_API_VERSION to a version such as v26.0.\n")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/?", storefront):
        parser.exit(2, "Set CONTENT_STOREFRONT_URL to an HTTPS store origin.\n")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", blog):
        parser.exit(2, "Set CONTENT_SHOPIFY_BLOG to the blog handle.\n")
    try:
        ZoneInfo(environment("CONTENT_GA4_TIMEZONE", "America/Toronto"))
        ZoneInfo(environment("CONTENT_SNAPSHOT_TIMEZONE", "America/Toronto"))
    except ZoneInfoNotFoundError:
        parser.exit(2, "Set content timezones to valid IANA timezone names.\n")

    shop_token = environment("CONTENT_SHOPIFY_ACCESS_TOKEN")
    shop_client_id = environment("CONTENT_SHOPIFY_CLIENT_ID")
    shop_client_secret = environment("CONTENT_SHOPIFY_CLIENT_SECRET")
    meta_token = environment("CONTENT_META_PAGE_ACCESS_TOKEN")
    if args.diagnose:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            return diagnose(client, org, shop, page, meta_token, version)
    with database() as lock, httpx.Client(timeout=30, follow_redirects=False) as client:
        lock.execute("select pg_try_advisory_xact_lock(hashtextextended(%s, 0)) as acquired", (f"content:{org}",))
        if not lock.fetchone()["acquired"]:
            print("A content sync is already running.")
            return 2 if platforms else 0
        def fetch_articles(c, account, credential):
            token = shop_token or shopify_token(c, account, shop_client_id, credential)
            return shopify_articles(c, account, token, storefront, blog)

        failed = False
        if "instagram" in selected and environment("CONTENT_INSTAGRAM_SYNC_ENABLED").lower() != "true":
            for name in ("instagram", "instagram_insights"):
                finish(org, name, "skipped", message="CONTENT_INSTAGRAM_SYNC_ENABLED is off on this service.")
        elif "instagram" in selected:
            from backend.instagram_sync import sync as sync_instagram
            failed |= sync_instagram(client, org, page, environment("CONTENT_INSTAGRAM_ACCOUNT_ID"),
                                     meta_token or environment("CONTENT_INSTAGRAM_ACCESS_TOKEN"), version,
                                     fallback=environment("CONTENT_INSTAGRAM_ACCESS_TOKEN"))
        if "shopify" in selected:
            failed |= discovery(client, org, "shopify", shop,
                                shop_token or (shop_client_secret if shop_client_id else ""), fetch_articles)
        if "facebook" in selected:
            failed |= discovery(client, org, "facebook", page, meta_token,
                                lambda c, account, token: facebook_posts(c, account, token, version))
        with database() as cur:
            repo.associate(cur, org, shop, page)
        if "shopify" in selected:
            failed |= report_items(client, org, "ga4", environment("CONTENT_GA4_PROPERTY_ID"), shop, days, args.backfill)
            failed |= report_items(client, org, "ga4_traffic", environment("CONTENT_GA4_PROPERTY_ID"), shop, days, args.backfill)
        if "facebook" in selected:
            failed |= organic_destinations(client, org, page, environment("CONTENT_GA4_PROPERTY_ID"), storefront, days)
        if "shopify" in selected and re.fullmatch(r"[0-9]+", environment("CONTENT_GA4_PROPERTY_ID")):
            from backend.channel_data import sync as sync_channels
            try:
                count = sync_channels(client, org, environment("CONTENT_GA4_PROPERTY_ID"),
                                      environment("CONTENT_GA4_TIMEZONE", "America/Toronto"), days)
                finish(org, "ga4_channels", "succeeded", count)
            except SOURCE_ERRORS as exc:
                failed |= finish(org, "ga4_channels", "failed", message=message(exc))
        elif "shopify" in selected:
            finish(org, "ga4_channels", "skipped", message="Set CONTENT_GA4_PROPERTY_ID on this service.")
        if "shopify" in selected:
            article_indexing(client, org, environment("CONTENT_GSC_SITE"), shop)
            failed |= report_items(client, org, "search_console", environment("CONTENT_GSC_SITE"), shop, days, args.backfill)
        if "facebook" in selected:
            failed |= post_insights(client, org, page, meta_token, version)
            failed |= page_insights(client, org, page, meta_token, version, days if args.backfill else 28)
        if "shopify" in selected:
            failed |= commerce_sync(client, org, shop, shop_token, shop_client_id, shop_client_secret, days)
            if environment("SHOPIFY_SESSIONS_ENABLED").lower() in {"1", "true", "yes"}:
                from backend.shopify_sessions import HistoricalRevision, sync as sync_sessions
                try:
                    token = shop_token or shopify_token(client, shop, shop_client_id, shop_client_secret)
                    finish(org, "shopify_sessions", "succeeded", sync_sessions(client, org, shop, token, days))
                except HistoricalRevision as exc:
                    # Validated append-only history. Keep the discrepancy visible without
                    # failing the independent daily reporting jobs.
                    finish(org, "shopify_sessions", "partial", exc.matched, message=str(exc))
                except ContentError as exc:
                    failed |= finish(org, "shopify_sessions", "failed",
                                     message=f"Check read_reports and Shopify sessions. {message(exc)}")
                except (UndefinedTable, UndefinedColumn, httpx.HTTPError, KeyError, TypeError, ValueError):
                    failed |= finish(org, "shopify_sessions", "failed",
                                     message="Check Shopify read_reports, store settings and sessions migration.")
    if "meta" in selected and environment("META_ADS_ORGANIZATION_ID") == org:
        try:
            counts = meta_ads.run_sync(org,int(environment("META_ADS_LOOKBACK_DAYS","90")))
            failed |= bool(counts.get("partial"))
            print(f"meta_ads: {'partial' if counts.get('partial') else 'succeeded'}. {counts}",flush=True)
        except meta_ads.SyncBusy:
            print("meta_ads: skipped. A paid-ads sync is already running.",flush=True)
        except UndefinedTable:
            print("meta_ads: failed. Apply 20261111000200_meta_paid_ads.sql.",flush=True)
            failed = True
        except (MetaAdsError,ValueError) as exc:
            text = str(exc) if isinstance(exc,MetaAdsError) else "Check META_ADS_LOOKBACK_DAYS (1-365)."
            print(f"meta_ads: failed. {text}",flush=True)
            failed = True
    if "chatgpt" in selected and environment("OPENAI_ADS_ORGANIZATION_ID") == org:
        from backend.chatgpt_ads import run_sync as sync_chatgpt, SyncBusy as ChatGPTSyncBusy
        from backend.connectors.chatgpt_ads import AdsError
        try:
            sync_chatgpt(org)
            print("chatgpt_ads: succeeded", flush=True)
        except ChatGPTSyncBusy:
            print("chatgpt_ads: skipped; sync already running", flush=True)
        except UndefinedTable:
            print("chatgpt_ads: apply 20261118000100_chatgpt_ads.sql", flush=True)
            failed = True
        except AdsError as exc:
            print(f"chatgpt_ads: {exc}", flush=True)
            failed = True
    if "reddit" in selected and environment("REDDIT_ADS_ORGANIZATION_ID") == org:
        from backend import reddit_ads
        from backend.connectors.reddit_ads import RedditError
        try:
            counts = reddit_ads.run_sync(org)
            print(f"reddit_ads: succeeded. {counts}", flush=True)
        except reddit_ads.SyncBusy:
            print("reddit_ads: skipped; sync already running", flush=True)
        except UndefinedTable:
            print("reddit_ads: apply 20261119000100_reddit_ads.sql", flush=True)
            failed = True
        except RedditError as exc:
            print(f"reddit_ads: {exc}", flush=True)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
