# Unified paid and organic reports

Release approved December 19, 2026. Applied the paid follow-up migration to Supabase and verified the constraint and unchanged row count. Existing Overview, order eligibility, last non-direct classification and scheduled collectors stay in place.

## Finding the code

- `frontend/app.py` routes Meta, Facebook and Instagram to `frontend/meta_performance.py` and Organic Marketing to `frontend/organic_report.py`. The separate content review still uses `frontend/organic_dashboard.py`.
- `frontend/reporting.py` shares the chart, boost display, report control and workbook/CSV serialization. Date selection uses the existing `meta-period:` session key per organization. Custom dates from Overview take priority.
- `backend/meta_performance.py` builds paid totals using ad-day rows for all placements and placement-day rows for a network. Campaign, ad set, ad, format and type are independent groupings of the same data. Never add the totals from different tabs. Lifetime uses stored delivery through the cutoff. Settings describe the latest discovery and may change.
- `backend/reporting.py` reads content history in bulk and reuses the organic measurement, conversion and platform adapters. The selected-period default includes earlier publications. Lifetime post observations use the last verified measurement per field, with an explicit latest option. Combined and paid fields remain distinct. A selected item or format excludes account-wide values. Organic reporting retains tagged last visits. Storewide attribution and unknown orders remain in Overview.
- `backend/commerce.py` optionally groups eligible orders and confirmed enquiries by day for organic reports. Grouping is off by default. GA4 sessions retain property dates. Daily gaps remain unknown. Different Facebook reporting offsets are shown separately when a single compatible series is unavailable.
- `backend/meta_analysis.py` and `backend/reporting.py` prepare numeric evidence and aliases. Both POST analysis routes rebuild the authorized scope and reject changed versions. An admin initiates generation. Cache entries are scoped to organization, data version, objective and comparison within the session. The standalone live Instagram account supplement is outside stored AI evidence. Downloads never invoke Groq.

## Release and verification

1. Apply `supabase/migrations/20261219000100_paid_followup.sql` after the original organic follow-up migration. It adds nullable attribution fields to the existing tenant-scoped conversation register. Confirm existing roles, uniqueness and row-level security in a migrated test database first.
2. Install requirements including XlsxWriter on Streamlit and the API. Deploy the API before the UI. No new cron task, tracking pixel or access token is required. Groq uses the existing server environment.
3. Run `python -m pytest -q -rs` with `TEST_LOCAL_UI=1`. In a test organization, verify duplicate conversation rejection, organic versus paid attribution, direct and unknown entries, and unchanged eligible Shopify totals. Paid product URLs carry campaign and ad IDs. Generated paid URLs stay in the session. The original organic link register persists in Supabase.
4. Compare identical date windows across all four pages. Check the actual contents of both Excel and CSV ZIP downloads. Use source precision when reconciling fractional placement costs. Preserve N/A for unavailable measures and do not sum unique reach or repeated post observations.
5. Confirm the worker and last successful sync in Connections & Sync. Check an admin analysis for each report and ensure a different date or selection excludes the prior analysis.

## Sample reconciliations

September 17 through December 15, 2026 had CAD 499.59 Meta spend, 18,365 impressions, 883 inline link clicks and one Shopify order attributed to Instagram Paid for CAD 314.50. Facebook and Instagram are a subset of Meta delivery. One Meta website purchase is independent evidence. The organic catalog had 20 Facebook posts, four Instagram items and four Shopify articles. No original post association was verified for the sampled paid delivery. Review the current source coverage before using these figures in another date range.

