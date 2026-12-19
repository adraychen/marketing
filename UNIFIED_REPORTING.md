# Unified paid and organic reports

## Current baseline

Production moved to [8ce8935](https://github.com/adraychen/marketing/commit/8ce89356490372b362d2343444f258b834ccb05c) on December 19. All three account scopes were verified on Overview, All Paid, Meta Ads, Facebook Ads and Instagram Ads. September 20 through December 18 Meta spend was CAD 511.02. All three pairs of paid workbooks and archives matched across 23 sheets each. AI generation was left for separate user testing. The [organic observation revision](ORGANIC_DASHBOARD.md) is local pending approval. Earlier release notes follow.

## Production verification

Deployed and verified December 19, 2026. GitHub `main` release [4d94be2](https://github.com/adraychen/marketing/commit/4d94be2859576b17926037e2561b1e6e16835ca4) · [Live dashboard](https://okoomarketing.streamlit.app/) · [Render health](https://marketing-5deu.onrender.com/health).

- Render returned `mode=live`, `full_reporting=1`, `meta_reporting=unified-1` and `review_ai=true`. Streamlit installed dependencies and confirmed the GitHub update. The sidebar still showed Meta 1.1. Check the API flag and the live report control when identifying this release.
- **Supabase migration already applied.** [20261219000100_paid_followup.sql](supabase/migrations/20261219000100_paid_followup.sql) ran directly in a transaction. The table had row-level security enabled. The three new columns were absent before execution. The `paid_enquiry_source` constraint validated and the row count remained zero. Do not rerun the additive SQL on production. Check schema and migration history separately before using a migration runner.
- The migration adds nullable `traffic_source`, `paid_campaign_id` and `paid_ad_id` to `marketing_organic_enquiries`. Keep the existing organization, platform and conversation uniqueness rule. A manual enquiry never creates a Shopify order or ad purchase.

### Live 90-day baseline

The signed-in browser retained **September 20–December 18, 2026** across all four pages. The previous window was June 22–September 19, 2026. Dates use America/Toronto. Reproduce these figures with custom dates because Last 90 days moves daily.

| Live page | Spend CAD | Impressions | Inline link clicks | Shopify orders | Shopify sales CAD | Excel sheets / ZIP CSVs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Meta Ads | 499.59 | 18,365 | 883 | 1 | 314.50 | 20 / 20 |
| Facebook Ads | 371.24 | 13,907 | 658 | N/A | N/A | 20 / 20 |
| Instagram Ads | 110.72 | 3,320 | 142 | 1 | 314.50 | 20 / 20 |
| Organic Marketing | — | — | — | — | — | 13 / 13 |

The November 14 Instagram Paid order appears once in the Meta rollup and once in the Instagram subset. Meta also reported one website purchase. Keep those attribution models separate. Other placements contribute to the Meta total. Retain unrounded placement costs for reconciliation.

Paid totals were flagged partial (`current_complete=false`). Shopify coverage ran October 18–December 17 and GA4 store coverage ran September 19–December 17. Cost per link click was N/A on all three pages. Do not infer zero from missing observations or calculate ratios from incomplete totals.

Organic Marketing used **Selected Period Performance**. It displayed 21 Facebook posts, 5 Instagram items and 4 Shopify Blog articles. Reddit was N/A. The blog showed 101 organic search impressions, 0 search clicks, 1 website session and 100% engagement. The export contained 30 content rows and 180 daily rows including the comparison period. Dashes above indicate measurements outside this cross-page comparison.

### Verification scope

All eight live files opened successfully. All 73 worksheet and CSV pairs matched on headers, row counts and values after accounting for numeric precision, Boolean encoding and CSV formula protection. Each page showed one download button. Wait for **Ready · Excel workbook** or **Ready · CSV ZIP archive** after switching formats. Streamlit can briefly retain the previous page’s figures during refresh.

Local regression run with `TEST_LOCAL_UI=1` passed 351 tests. Five skipped tests required a migrated test database or authorized Google Ads credentials. [Reporting tests](tests/test_unified_reporting.py) cover filters, dates, contact isolation, export safety, boost accounting and AI evidence. [Navigation tests](tests/test_ui.py) cover the demo UI.

Live AI generation was left to the user. Local AI tests used simulated responses. Production enquiry writes and a fresh scheduler run were outside this verification. Existing Overview, eligibility, attribution and scheduled collectors were preserved.

## Finding the code

- `frontend/app.py` routes Meta, Facebook and Instagram to `frontend/meta_performance.py` and Organic Marketing to `frontend/organic_report.py`. The separate content review still uses `frontend/organic_dashboard.py`.
- `frontend/reporting.py` shares the chart, boost display, report control and workbook/CSV serialization. Date selection uses the existing `meta-period:` session key per organization. Custom dates from Overview take priority.
- `backend/meta_performance.py` builds paid totals using ad-day rows for all placements and placement-day rows for a network. Campaign, ad set, ad, format and type are independent groupings of the same data. Never add the totals from different tabs. Lifetime uses stored delivery through the cutoff. Settings describe the latest discovery and may change.
- `backend/reporting.py` reads content history in bulk and reuses the organic measurement, conversion and platform adapters. The selected-period default includes earlier publications. Lifetime post observations use the last verified measurement per field, with an explicit latest option. Combined and paid fields remain distinct. A selected item or format excludes account-wide values. Organic reporting retains tagged last visits. Storewide attribution and unknown orders remain in Overview.
- `backend/commerce.py` optionally groups eligible orders and confirmed enquiries by day for organic reports. Grouping is off by default. GA4 sessions retain property dates. Daily gaps remain unknown. Different Facebook reporting offsets are shown separately when a single compatible series is unavailable.
- `backend/meta_analysis.py` and `backend/reporting.py` prepare numeric evidence and aliases. Both POST analysis routes rebuild the authorized scope and reject changed versions. An admin initiates generation. Cache entries are scoped to organization, data version, objective and comparison within the session. The standalone live Instagram account supplement is outside stored AI evidence. Downloads never invoke Groq.

## Setup for new environments and future release checks

1. On databases missing the new columns, apply `supabase/migrations/20261219000100_paid_followup.sql` after the original organic follow-up migration. It adds nullable attribution fields to the existing tenant-scoped conversation register. Confirm existing roles, uniqueness and row-level security in a migrated test database first.
2. Install requirements including XlsxWriter on Streamlit and the API. Deploy the API before the UI. No new cron task, tracking pixel or access token is required. Groq uses the existing server environment.
3. Run `python -m pytest -q -rs` with `TEST_LOCAL_UI=1`. In a test organization, verify duplicate conversation rejection, organic versus paid attribution, direct and unknown entries, and unchanged eligible Shopify totals. Paid product URLs carry campaign and ad IDs. Generated paid URLs stay in the session. The original organic link register persists in Supabase.
4. Compare identical date windows across all four pages. Check the actual contents of both Excel and CSV ZIP downloads. Use source precision when reconciling fractional placement costs. Preserve N/A for unavailable measures and do not sum unique reach or repeated post observations.
5. Confirm the worker and last successful sync in Connections & Sync. Check an admin analysis for each report and ensure a different date or selection excludes the prior analysis.

## Earlier local sample · different dates

September 17 through December 15, 2026 had CAD 499.59 Meta spend, 18,365 impressions, 883 inline link clicks and one Shopify order attributed to Instagram Paid for CAD 314.50. Facebook and Instagram are a subset of Meta delivery. One Meta website purchase is independent evidence. The organic catalog had 20 Facebook posts, four Instagram items and four Shopify articles. No original post association was verified for the sampled paid delivery. Review the current source coverage before using these figures in another date range.
