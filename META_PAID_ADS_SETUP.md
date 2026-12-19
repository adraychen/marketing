# Connect Okoo paid Meta ads

## Controlled account reporting · local implementation pending release

The last verified production release is documented in [Unified reporting](UNIFIED_REPORTING.md). Production deployment and the first production backfill require separate approval. Keep the current Render token and primary account environment variable. No new schema or credentials are required.

The reviewed inventory lives in [backend/meta_accounts.py](backend/meta_accounts.py). The scheduler and manual sync use the same two-account runner. Each import uses its own advisory lock, transaction, coverage dates and history. A partial run preserves successful accounts and returns a failure signal to the scheduler. Placements can fail independently. A successful ad refresh then retains prior placement observations and marks them unavailable for a complete breakdown.

| Account | Import policy |
| --- | --- |
| 2966294073730346 | Existing primary account, all delivery |
| 1684581933007896 | Exact reviewed ad, campaign and ad set combinations only |
| 708474926577488 | Excluded from collection and reporting |

The secondary account uses Canada/Eastern. Its first sync includes December 16, 2026 even with a short configured lookback. Both accounts end at yesterday in account time. The reader scans secondary discovery and delivery in memory. Only approved resources and performance are saved. Unverified IDs and review reasons appear under Data availability and synchronization. Review Page, Instagram, destination and campaign evidence before updating the allowlist. Never authorize a whole personal account on the basis of a name or URL.

- Instagram promotion `120250533577790543` has verified source media `18153897481566287`. Preserve this source ahead of placement-specific effective IDs.
- Website ad `120250533558890543` has a link creative. Both Facebook and Instagram delivered it. Use actual publisher breakdowns.
- Use the unbroken daily rows once for Meta. Compare platform and account subtotals using unrounded amounts. Individual account filters only receive externally attributed outcomes with unambiguous account evidence. Overview store totals remain store-wide.
- After approval, deploy the API, scheduler and frontend together. Check both account run records and coverage after the first refresh. Verify the December 16–18 secondary baseline of CAD 11.43, 1,481 impressions, 81 clicks, 75 link clicks, 60 landing page views and three messaging starts. Facebook contributed CAD 5.11 and Instagram CAD 6.32. September 20–December 18 reconciled locally to CAD 499.59 primary and CAD 511.02 combined.
- Regression coverage lives in [tests/test_meta_multi.py](tests/test_meta_multi.py). Treat results from local replays separately from live deployment verification. Use an isolated migrated test database for repeat import and outage checks.

## Overview 3 purchase coverage

[Overview](OVERVIEW.md) uses the website purchase action `offsite_conversion.fb_pixel_purchase`. Do not sum overlapping Meta purchase categories. When rows share one attribution setting but purchase reporting is incomplete, a positive reported subtotal appears as partial and CPA stays N/A. Missing counts do not establish zero. All Paid labels this subtotal separately. Shopify orders and Meta purchases use independent attribution and must never be added together.

The primary integration reads all Meta placements in **2966294073730346**, including Instagram when used. Organic Facebook Page credentials and metrics remain separate. No Meta campaigns, budgets, permissions, or ads are modified.

## 1. Apply the migration

Run `supabase/migrations/20261111000200_meta_paid_ads.sql` in the Supabase SQL Editor for the database used by both the backend and content cron. Apply it once. The four new tables all start with `marketing_meta_ads_` and use organization membership read policies.

Deploy the updated repository to the Render backend, the existing content cron, and Streamlit. Existing commerce migration and configuration are separate prerequisites for Shopify commerce metrics, not for Meta paid imports.

## 2. Set Render environment variables

Add these to **both the FastAPI backend service and okoo-content-marketing-sync**:

```dotenv
META_ADS_ORGANIZATION_ID=<copy the existing CONTENT_ORGANIZATION_ID value>
META_ADS_ACCOUNT_ID=2966294073730346
META_ADS_ACCESS_TOKEN=<paste the existing ads_read system-user token privately in Render>
META_ADS_API_VERSION=v26.0
META_ADS_LOOKBACK_DAYS=90
META_ADS_TOKEN_EXPIRES_AT=<exact ISO timestamp including timezone, or leave blank>
```

Use the organization UUID, not your Supabase user UID. Copy it from the working content cron. Do not enter the literal angle-bracket placeholders. Keep the token out of Git, screenshots, chat, and Streamlit secrets. Do not replace `CONTENT_META_PAGE_ACCESS_TOKEN`, which serves the organic Page integration.

The existing Okoo Integration system user must retain assigned access to the ad account and the token must belong to its authorized Meta app with `ads_read`. No new token or publishing permission is requested by this connector.

Record the exact expiry shown by Meta Access Token Debugger, such as `2027-01-08T00:00:00Z`, only if that is the actual expiry. Do not copy that example date blindly. If unknown, leave the value empty. Expiry is labeled operator supplied, never API verified. The UI warns within seven days and unknown expiry remains explicit. Updating the token also requires updating its recorded expiry. Renew the 60-day token before it expires.

## 3. Verify and import

In the content cron shell, `python -m backend.content_jobs --diagnose` checks the configured account via a read-only GET. Look for `Meta paid account access verified: True`. This check confirms account access, not every creative-field or Insights permission.

Trigger the existing cron command `python -m backend.content_jobs`, or use **Connections & Sync > Meta Paid Ads > Sync Meta paid ads** as an organization admin. No separate cron is needed. Look for `meta_ads: succeeded` with campaigns, adsets, ads, and daily_ad_rows counts. The Meta import runs after content sources when `META_ADS_ORGANIZATION_ID` matches the cron organization.

Check the dashboard at **Paid Advertising > Meta Ads**, the **Overview / All Paid** table, and **Reports & AI Insights > Facebook Paid Ads**. Report campaign checkboxes filter settings, ad sets, creative, and daily metrics together. The source starts selected in a fresh report session once an import exists. Existing checkbox choices are retained.

## Data definitions and limits

- Every run refreshes the configured lookback (default 90 completed days) in the ad account timezone. A complete empty delivery response can establish zero spend/clicks. Missing date coverage never establishes zero.
- All remote Marketing API requests are GET. Only the app's own database is written. Fully fetched responses replace the covered daily window atomically. Failures preserve prior data and record a sanitized error. Manual and scheduled Meta syncs use the same account lock.
- Campaign, ad set, and creative metadata are latest-known settings, not historical settings on each delivery day. Raw budgets/bids use API minor currency units. Spend/Insights monetary fields use the account currency in major units. Do not add campaign and ad-set budgets or assume missing budgets are zero.
- Daily Insights use the ad-set unified attribution setting and `action_report_time=impression`. The returned attribution setting and raw action categories are retained. Website purchase count/value use only `offsite_conversion.fb_pixel_purchase`. Absent categories are unavailable rather than inferred as zero. Purchase, omni-purchase, and website purchase categories can overlap and must not be added.
- Reach and frequency remain daily per-ad observations and are not summed into campaign/account totals. No publisher-placement breakdown is requested, so these are Meta paid totals, not Facebook-only delivery.
- Existing-post, catalog, dynamic, or inaccessible ads may expose partial metadata. Historical delivery rows without accessible campaign metadata are labeled metadata unavailable. Creative stores returned body/title, story/asset specifications, destination/UTM tags, and media references where available.
- Meta paid results are separate from organic Page/post Insights and canonical Shopify order totals. A promoted Page post can appear in both systems. Do not add their overlapping visibility measures or attributed purchase counts.
- AI exports contain paid metrics and creative for further analysis. This integration does not add automatic Meta AI generation or paid publishing.

## Validation

Automated tests cover GET-only requests, trusted-host pagination, sanitized permission/expiry/rate-limit errors, exact conversion-category selection, campaign filtering, no deletion on failed imports, and protected API routes. An optional `TEST_DATABASE_URL` test checks repeated imports and tenant RLS in a migrated test database. Real token access and production database execution require the configuration above and are not implied by local tests.

API references: [Meta Marketing API](https://developers.facebook.com/docs/marketing-api/), [Meta official Python SDK account/Insights parameters](https://github.com/facebook/facebook-python-business-sdk/blob/main/facebook_business/adobjects/adaccount.py), [creative fields](https://github.com/facebook/facebook-python-business-sdk/blob/main/facebook_business/adobjects/adcreative.py).


## Diagnose a rejected Meta request

If a paid import fails with a generic request error, deploy the current diagnostic update and run this in the content cron shell:

```text
python -m backend.content_jobs --diagnose-meta
```

This dedicated check reads the configured account, full campaign/ad-set/ad/creative field sets, and one completed day of Insights. It does not open a database connection or change Meta assets. It continues after a metadata failure to identify whether Insights is independently accessible. The output identifies request stage, HTTP status, numeric Meta code/subcode, and a rejected field when it can safely match a requested schema field. Raw API messages, tokens, and paging URLs are not printed. Share those diagnostic lines to identify the next fix. An account-only access check cannot establish that every requested metadata field or Insights query is supported. The command exits 1 when any probe fails.


### Metadata failures with subcode 1815001

The connector excludes `DELETED` from the campaign, ad-set, and ad account-list status filters. The previous filter included it on all three edges, producing the observed HTTP 400 / code 100 / subcode 1815001 failures. Archived, paused, and active resources remain requested. Historical Insights are fetched separately without that filter, and inaccessible metadata stays labeled unavailable. After deploying this correction, rerun `--diagnose-meta` to verify the live metadata queries, then run the normal sync. A successful one-day Insights probe with zero rows does not establish zero delivery across the full import period. Token settings and database schema do not change for this fix.

## Unified report release

The unified reports are live on Meta Ads, Facebook Ads and Instagram Ads. The paid enquiry migration is already applied in production. See the [December 19 production verification](UNIFIED_REPORTING.md#production-verification) for verified placement totals, partial coverage and the Excel and ZIP checks. No change to the Meta import schedule or permissions is required. Campaign, ad set, ad and creative format rows are different groupings of the same delivery. Excel and CSV ZIP use the same report data.
