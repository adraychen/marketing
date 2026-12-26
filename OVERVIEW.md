# Overview 3 maintenance and production checks

## Website Visits change on December 26, 2026

Website Visits uses only `marketing_shopify_sessions_daily.shopify_human_sessions`. The previous GA4 source is preserved at `marketing_ga4_store_daily.metrics->>'sessions'`. Channel GA4 traffic is separate. Order Conversion Rate uses eligible orders divided by human sessions only for complete matched periods with a positive denominator. The legacy session checkout measure remains stored. Earlier deployment notes below describe previous releases.

Apply `20261226000100_shopify_human_sessions.sql` before deploying. The existing Render `backend.organic_checkpoints --scheduled` entry point calls `backend.human_sessions.scheduled` after ordinary work. Reuse SHOPIFY_SESSIONS_ENABLED and read_reports. Check `marketing_content_sync_runs` source `shopify_human_sessions` separately from `shopify_sessions`. A successful run skips later hourly attempts that shop day. Failed attempts retry next hour. Bounded date pages cover missing days, recent revisions and weekly history. Preserve NULL gaps. Do not fill missing days using GA4 or assume zero.

The first production run covered October 7 through December 25, 2026 in America/New_York with 80 distinct dates, seven measured zeros and 2,013 human sessions. Reconcile the Overview traffic CSV by summing daily numeric rows excluding Total. The one-time API check is in sync history under `shopify_human_check`. Its results are historical evidence only.


[Live dashboard](https://okoomarketing.streamlit.app/) · [Overview 3 release f33257b](https://github.com/adraychen/marketing/commit/f33257bc88a60899596d2e0fadd4bc08b5e1b41a) · [API health](https://marketing-5deu.onrender.com/health) · [Render content worker](https://dashboard.render.com/cron/crn-dbnb4a9srm7s738u65k0/events)

For the subsequent paid and organic detail-page release, see the [December 19 production verification](UNIFIED_REPORTING.md#production-verification). The live check covered the four reporting pages and their exports. The original Overview checks below remain a separate baseline.

Overview 3 was verified December 16, 2026 Toronto time. The release identifier uses December 17 UTC. Start here before changing Overview. Preserve the six KPI cards, chart, date controls, compact tables and existing detail-page integrations.

## Where to make changes

| File | Responsibility |
|---|---|
| `backend/overview.py` | Tenant-scoped, repeatable-read snapshot, KPI totals, date windows, coverage and social aggregation |
| `backend/commerce.py` | Canonical Shopify order import, eligibility, amounts and local dates. The Overview query left joins attribution to eligible orders |
| `backend/order_attribution.py` | ShopifyQL last non-direct click, first and last visits, source classification and channel totals |
| `backend/content_jobs.py` | Scheduled order import followed by separate attribution sync and status recording |
| `backend/overview_paid.py` | CAD delivery, placement reconciliation and partial Meta purchase counts |
| `backend/content_repository.py`, `backend/overview_samples.py` | Latest independent post observations and additional Overview-only metrics |
| `backend/organic_scope.py` | Verified organic scope shared with the organic detail pages |
| `frontend/overview.py`, `frontend/overview_data.py`, `frontend/overview.css` | Navigation, rendering, formatting and responsive layout |

## Sales reconciliation

Use [Shopify attribution rules](CHANNEL_ATTRIBUTION.md#overview-sales-by-marketing-channel) for the source hierarchy. The KPI cards and channel rows share the same eligible sales dataset. Group only the selected shop and dates. A single order can contribute to only one channel. Sum the channel rows **excluding Total** and compare both orders and sales to the cards. Never add platform conversions to Shopify orders.

The coverage percentage measures identified sources among eligible orders. Direct and known platforms with unspecified traffic count as identified. Unattributed orders remain in the denominator and sales totals. No eligible orders means N/A coverage. A period can have 100% attribution among retained orders while historical order coverage is partial. Inspect both Shopify and Shopify attribution under Data Synchronization Status.

## Verified production baseline

Use fixed dates for comparisons. Rolling presets move daily. Figures below reflect the production snapshot through December 15, 2026. The signed-in checks covered the 30-day and 90-day views. The report was also checked against Supabase for seven days, Lifetime and the single order date.

| Inclusive period | Eligible orders | Store sales CAD | Identified | Facebook publications / combined views |
|---|---:|---:|---:|---:|
| Dec 9–15 | 0 | 0.00 | N/A | 5 / 44 |
| Nov 16–Dec 15 | 0 | 0.00 | N/A | 12 / 237 |
| Sep 17–Dec 15 | 1 | 314.50 | 100% | 20 / 395 |
| Lifetime through Dec 15 | 1 | 314.50 | 100% | 20 / 395 |
| Nov 14 only | 1 | 314.50 | 100% | No Facebook publications |

The November 14 sale was **Instagram / Paid**. ShopifyQL returned `marketing_channel=meta_ads`, `referring_channel=instagram` and `traffic_type=paid`. Both journey visits named Instagram. Campaign `okoo_promaster_10day` used `utm_source=facebook`, `utm_medium=paid_social` and `utm_content=promaster_original_photo`. The source tag alone would misidentify the placement. Keep this as regression evidence, never a hard-coded classification.

For September 17–December 15 the live Overview and All Paid agreed on CAD 1,091.07 spend, 74,526 impressions and 1,490 clicks. Meta reported one Instagram website purchase under a seven-day click setting. Only one of 31 Instagram delivery rows supplied a purchase count. Overview showed **1 (partial)** and CPA N/A. All Paid showed **Reported subtotal**. Facebook purchase counts were unavailable. Avoid adding overlapping action types or combined Meta and placement totals.

The live organic detail report confirmed 20 Facebook posts and four Instagram items. Overview showed 13 Facebook reactions on 12 posts, two shares on two posts, four link clicks on two posts and eight post clicks across 20 posts. Comments lacked permission. Missing non-ad buckets prevented a view split. Instagram reported 26 views, zero interactions and 0.00% engagement. See [organic scope](ORGANIC_DASHBOARD.md#overview-and-organic-marketing) for why the two pages differ.

## Release and verification checklist

1. Check the current branch and diff in `marketing_dashboard`. Apply [the attribution migration](supabase/migrations/20261217000100_order_attribution.sql) before deploying code that joins the table. It was applied in production for this release. Keep database credentials and customer records out of documentation.
2. Run the suite from the repository in PowerShell. The last run passed 333 tests including local page navigation. Four tests required migrated test databases and one required live Google Ads credentials. Never substitute production for a disposable test database.

   ```powershell
   $env:TEST_LOCAL_UI = '1'
   .\.venv\Scripts\python.exe -m pytest -q -rs
   git diff --check
   ```

3. For focused checks use `tests/test_order_attribution.py`, `tests/test_commerce.py`, `tests/test_overview.py`, `tests/test_organic_scope.py` and `tests/test_ui.py`. Cover duplicate IDs, failed journey requests, unknown versus direct, referral-only social traffic, unmatched observations, partial purchases and confirmed zeros.
4. For coordinated releases keep `backend/main.py`, `frontend/app.py` and `frontend/marketing_overview.py` in sync. This release returned `overview-2026-12-17.1` from health and showed **Overview 3** on Streamlit. Verify the actual response after deployment. This rollout needed a clean Render API rebuild and a Streamlit reboot after stale versions persisted. A reboot signs users out.
5. The existing Render job runs `python -m backend.content_jobs` daily at 20:00 UTC. The manual verification run of that job recorded successful Shopify orders, attribution, 70 session days and GA4 store imports. Facebook insights were partial. Check the latest per-source rows in `marketing_content_sync_runs` and confirm the attribution record was refreshed. Do not create a duplicate schedule.
6. In the signed-in app verify the fixed periods above, a zero-order range and a range outside known history. Check both detail buttons. They passed the 90-day range correctly. Returning via the sidebar reset Overview to the default 30 days in this release. Reapply the desired selection before the next comparison. Organic detail requests can take over a minute. Wait until the loading indicator disappears before reading results.
