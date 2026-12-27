# Reporting calendar, lifetime and sync audit

## Production acceptance

Code releases 063ffbf and 0e8178c. Verified December 26, 2026 Toronto. No schema changes or forced imports.

- **16 · High**. Live Overview showed 9 sessions on December 25, 140 for December 19–25 and 188 for November 27–December 3. The seven-day comparison was +59.1%. Historical organic December 1–24 compared with November 7–30. Its latest eligible reading was December 24 at 20:01 UTC. The later manual CSV was excluded.
- **17 · High for available history**. All 765 lifetime Website Visits export dates matched Supabase individually, including 685 unavailable days and seven explicit zeros. Live totals matched the baseline below. The oldest retained order record dates to October 13, while confirmed order import starts October 18. The dedicated Meta report uses full precision. Rounding the three placement subtotals separately gives CAD 528.81, one cent below the correct total. Do not change delivery records to compensate.
- **19 · High for operational dashboard feeds**. Render's scheduled December 26 20:00 EST run succeeded. The Instagram lifetime report reproduced the latest database observation at 2026-12-27 01:01:33.817596 UTC across an eight-item cohort. Its observation is newer than the completed-day cutoff by explicit selection. The hourly run started before deployment. Per-scan status rows and the revised handling of legacy session revisions have automated coverage only at this checkpoint. At the next normal hourly run check facebook_checkpoints and instagram_checkpoints. At the next 20 UTC run verify legacy revisions report partial only when all day keys exist. Do not force imports just for verification.

149 targeted tests passed with disposable PostgreSQL. Follow-up Overview and refresh checks passed. One Streamlit navigation test exceeded its default three-second timeout and passed with a 20-second allowance. The live check also found a retained Overview module. The second release refreshed it and the same signed-in session showed the new history guidance. Prior report and AI tests cover shared scope/version handling. No new AI generation was requested.

Baseline December 26, 2026 Toronto. Source definitions are inherited from OVERVIEW.md, META_PAID_ADS_SETUP.md, ORGANIC_DASHBOARD.md and UNIFIED_REPORTING.md through b44b26d. Recheck the following boundaries after reporting changes. Use stored data and fixed dates for regression checks.

## Business dates

Overview, Meta Ads, Facebook Ads, Instagram Ads and Organic Marketing use completed Toronto days. Last 7/30/90 end yesterday. Custom is inclusive and supports yesterday alone. There is no Today or calendar-month preset in these controls. Custom month ranges compare against the preceding equal number of days. Lifetime has no comparison. December 19–25 compares with December 12–18, December 14–23 with December 4–13 and December 1–24 with November 7–30. Zero baseline, missing or incomplete operands suppress relative change.

Use local midnights for timestamped observations, including 23/25-hour days. PostgreSQL stores snapshot instants with time zones. Toronto, New York (Shopify) and Canada/Eastern (secondary Meta) align for these dates. Respect Pacific daily aggregates and CSV export zones. Do not rebucket aggregate days. Organic latest can include newer readings only when explicitly selected. The All Paid overview drill-down and editable link register have a 366-day limit. Use the dedicated Meta lifetime report for older delivery.

## Available history through December 25

Read-only production checks found 765 Overview dates from November 21, 2024. Shopify human sessions measured 80 dates from October 7, 2026, totaling 2,013. Order coverage begins October 18 with one observed order and CAD 314.50. Lifetime conversion and blended order cost are unavailable for mismatched windows. Both Meta accounts cover September 27 onward with CAD 528.82, 22,064 impressions, 1,137 clicks and 1,074 link clicks. Use retained rows outside rolling imports and preserve coverage gaps. Daily totals feed ratios. Never sum distinct audiences or cumulative post readings.

## Operational checks

[Render runs](https://dashboard.render.com/cron/crn-dbnb4a9srm7s738u65k0/runs) uses `python -m backend.organic_checkpoints --scheduled` every hour UTC. At 20 UTC (15 EST or 16 EDT) it runs full discovery, insights, orders, attribution, GA4 and Meta Ads. Other hours check recent posts and due snapshots. Human sessions run once per successful shop day with hourly retries. No second scheduler or web credentials required.

December 26 UTC source completions were human sessions 17:18, Instagram discovery and insights 20:02 (8), Facebook discovery 20:02 (24), partial post insights 20:06 (24), GA4 channels 20:04 and store 20:06, Shopify orders and attribution 20:06 and both Meta accounts 20:07. Last observed social updates were 23:01. The daily job exited 1 for a revision in legacy all-traffic sessions. On complete key coverage only, retain append-only history and report revisions as partial. Investigate missing days or actual request failures. Never replace Website Visits with legacy sessions.

Use marketing_content_sync_runs and marketing_meta_ads_sync_runs. Worker and manual origins are tagged on new content events only. A skipped request retains the last processed outcome. Hourly scan success with zero rows means no new snapshots, never zero activity. Check the last success alongside partial or failed outcomes. Review scans after three hours and daily jobs after 48 hours. Review Facebook detailed CSV weekly and after promotions. December 26 UTC active imports at 03:41 reflect observations at 03:08 Facebook and 03:13 Instagram. CSV refresh is manual. Newest eligible field wins, reversed batches are excluded. Run the focused tests in tests/test_technical_reporting.py with a disposable migrated TEST_CONTENT_DATABASE_URL.
