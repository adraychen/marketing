# Organic Marketing

## Business Suite and Reel reporting · December 25, 2026 Toronto

Migration `20261226000100_meta_suite.sql` adds two private RLS tables. The server scopes every query by organization. Admin-only actions use `/orgs/{org}/content/suite/{action}`. The existing hourly cron now reads one recent discovery page per platform without deactivating older records. Full daily discovery remains authoritative. Target windows are 1, 6, 24, 48, 72, 168, 336 and 720 hours, then lifetime. Existing snapshots record actual readings only. Explicit unsupported metrics have a seven-day per-object cooldown.

Select Meta, Published during selected dates, Lifetime Performance and Latest available to compare a December 1–24 publication cohort with exports obtained on December 25. Through-end mode excludes later files. Open Business Suite in Organic Marketing for a UTF-8 lifetime post CSV. Choose the source publication timezone and enter the export instant including offset. Check matched IDs and preview before import. Reverse or restore a batch by ID. The original Okoo downloads use Pacific publication time (confirmed by UTC API timestamps) and file modification time as an export proxy. Facebook Page 61596020173678 maps to 1448087135051498 through matching compound IDs and verified Reel URLs. The December 8 photo with ID 122118569349534005 is unmatched. Never match by caption. Initial detailed Facebook batch has 12 rows, 124 organic views and zero boosted views. Instagram has 7 exact matches. No raw CSV, login data or customer data is committed.

Use the Distribution worksheet for a single lifetime row per content item. Business Suite lifetime and Retention intervals are evidence by batch. Do not add overlapping rows. The API registry reflects observed results, not guaranteed support. Reach and viewers remain distinct. Marketing API delivery data and store orders retain their existing attribution gates. Advertising dates describe observed activity only. Missing links do not prove a post was never promoted. Compare Reels in the AI selector and inspect age, sample sizes and native watch times before acting.

[Instagram Media Insights](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights) documents organic views and all-surface total_views. [Page insights](https://developers.facebook.com/docs/graph-api/reference/insights/) documents separate ad and follower splits. [Video insights](https://developers.facebook.com/docs/graph-api/reference/video/video_insights/) distinguishes Reel segments and conventional video intervals. Business Suite CSV interval duration remains unverified.

## Previous release · December 19, 2026

Baseline [8ce8935](https://github.com/adraychen/marketing/commit/8ce89356490372b362d2343444f258b834ccb05c) is the verified multi-account production release. The following changes shipped in 131f4b1 and 8cab7e3. They supersede older reporting guidance below for the shared organic page only.

- The Meta selector in `frontend/organic_report.py` uses the same endpoint as Facebook and Instagram. Count publications independently by platform. A long matching caption within one day indicates shared copy only. Do not deduplicate creatives without verified media identity.
- `backend/reporting.py` selects tenant-scoped evidence. `backend/organic_observations.py` verifies each reading through the Toronto cutoff. Existing counters use the first and last valid in-range observation. New publications use the reported count through the observed instant. Endpoints do not represent complete calendar days. A lower endpoint is unavailable. Intermediate corrections are flagged. Never sum successive snapshots, distinct reach, or combined and paid views.
- Exports retain selected, previous and through-end lifetime detail under every display basis. A latest override affects the display and its Content sheet only. Lifetime date ranges have no preceding period. The lifetime snapshot sheet records actual readings in the selected range. Website and enquiry evidence stays on its own calendar dates. Only identified tags and confirmed organic enquiries count.
- Rates per day use actual elapsed hours. A short observation is volatile. Compare like ages and definitions only. Paid comparisons repeat the original evidence for context and are already included in paid totals. AI receives caption features and model references, never the full caption or private enquiry log. A theme is a hypothesis.
- The existing daily Render job discovers publications and collects lifetime observations. Use `python -m backend.organic_checkpoints --scheduled` on the existing Render job at `0 * * * *` UTC. At 20 UTC this runs the original daily sync including both platforms. Other hours run the targeted collector. For a manual full sync use `python -m backend.content_jobs`. It reads active discovered posts due in the next hour, shares the content lock and preserves same-day checkpoints even if unchanged. Targeted scans do not run paid or commerce jobs. Check the next job log for each platform and compare actual observation timestamps. Discovery delays, lock overlap, API errors and hourly granularity can leave incomplete windows. Only an observation exactly at the target measures the full requested window.
- No SQL migration is needed. Keep the existing daily job. Verify `marketing_commerce_coverage` after each run. The scheduled 20:00 UTC refresh queries completed days, so the latest selectable date can temporarily lead imported GA4 and Shopify dates before the next run.
- Test `tests/test_organic_observations.py` plus the full suite with an isolated migrated PostgreSQL test database and `TEST_LOCAL_UI=1`. Never assign the production URL to test database variables.

### December 1–18 local validation

The December 19 daily job brought GA4 store and channels and Shopify orders through December 18. Instagram insights succeeded. Facebook post insights remained partial. Supabase returned Graph error 10 for comments, no explicit non-ad view bucket, and no usable share count. No new permission has been requested.

Read-only sample generation used a single repeatable-read Supabase snapshot. The Meta, Facebook and Instagram reports reconciled across both bases, previous-period rows, coverage, windows and all 330 in-period observations. Facebook had 21 records, 10 newly published, 100 combined observed views including 91 from new posts, and 406 through-end lifetime views. Instagram had five new publications and 38 organic views, with zero reported interactions. Four pairs had matching captions. No exact age boundary was observed. The Promaster Dive post 18153897481566287 linked to paid ad 120250533577790543 with CAD 5.73 and three conversations. The November sale remained Instagram Paid, one order at CAD 314.50.

Each local workbook matched all 28 CSV files, 61,029 cells across the three pairs. The suite passed 386 tests with one authorized live Google Ads check skipped. AI evidence was validated locally without calling Groq. These are local results, not live UI verification. No change to the production scheduler has been made.

See the [December 19 production verification](UNIFIED_REPORTING.md#production-verification) for the current page, source files and verified exports. The September 20–December 18 live window had 30 content items. The earlier 28-item sample used a different window. Use the reporting basis and cutoff in the exported Report scope sheet when comparing results.

## Overview and Organic Marketing

The [Overview 3 table](OVERVIEW.md) uses one publication cohort and keeps the latest valid lifetime value of each metric independently through the end date. Missing later fields can leave an earlier verified value in place. Never sum repeated snapshots. Display partial counts with post coverage, unavailable metrics as N/A and explicit zeros as zero.

Facebook combined views can include boosted delivery. Show verified organic and paid splits separately without adding them to combined views. Reactions by type, shares and post clicks remain usable when comments or splits are missing. Link clicks require explicit link-click evidence. Only a complete interaction total or all required components from one observation support a total. Engagement uses matching interaction and view timestamps per post and a positive aggregate denominator. Never sum unique reach across posts.

The Organic Marketing detail page keeps verified organic scope. Its Facebook views require an explicit non-ad breakdown. Combined Overview figures do not qualify for organic-only exports or rankings.

## Organic-only scope

The dashboard, summaries, content comparisons and exports share the scope checks in
`backend/organic_scope.py`. Apply the policy to each metric before computing rates,
trends or rankings. The raw API observations remain available for diagnostics.
A blank and a reason indicate missing evidence. A reported organic zero remains zero.
Mixed totals and unknown measurements are excluded from both performance scopes.
The API projects legacy observations again at read time. It withholds mixed values
even from an old renderer. Graph v26.0 and timestamped, compatible measurements
are required. Release checks compare API, Streamlit and renderer versions.
Apply `supabase/migrations/20261215000100_organic_followup.sql` for saved links
and conversations before deploying the API, content worker and Streamlit app.
No historical performance rows need rewriting.

## Metric sources

| Source | Included evidence | Excluded evidence |
|---|---|---|
| [Facebook Post Insights](https://developers.facebook.com/docs/graph-api/reference/insights/) v26 | The explicit non-ad segment of lifetime `post_media_view` requested with `breakdown=is_from_ads`, stored as `post_media_view_organic` | The unsplit view counter, follower split, unique viewers, reactions, comments, shares, video counters and clicks. The post engagement rate lacks a verified numerator. |
| Facebook Page Insights | Daily `page_video_views_organic` counts plays reaching three seconds or nearly the whole video for shorter clips. Explicit manual organic Page observations stay separate. | Total and paid plays, net follows, audience counts and combined manual observations. The Page series cannot fill a post metric. |
| [Instagram Media Insights](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights) | Lifetime Graph media `views`, `likes`, `comments` and `total_interactions` on the original media or carousel parent. Divide interactions by positive views from that observation. | `total_views`, `total_likes` and `total_comments` include promotions. The current imports lack sufficient evidence for standalone shares, saves, reach and watch time. |
| Instagram account | An explicit ORGANIC bucket in the selected period up to 30 days | Account totals, individual media surfaces and reach estimated by subtraction. |
| Shopify Blog | Search Console page and query results kept separate. GA4 article views and landing sessions use Organic Search, Social, Shopping or Video session groups. Engagement rate uses complete organic engaged sessions and sessions for the same dates and property. | All-source landing reports, advertising media, unclassified sessions and shared destination traffic. |
| Paid Ads | Existing ad delivery and campaign definitions. A Meta campaign website match needs a unique source, paid medium and campaign tuple. | Paid post segments overlapping ad delivery, unpartitioned content totals, organic tags and conflicting campaign identifiers. |

Reddit organic collection is unavailable. A publication or lack of advertising in a date
window provides no evidence about lifetime distribution. Never subtract paid unique
reach from total reach. An absent or contradictory split keeps the result unavailable.

## Lifetime content and selected dates

Use Toronto calendar days for publication, enquiry and cutoff dates. Store absolute
times in UTC. **Through selected end date** remains the default. It selects each
metric's last eligible lifetime observation through the end of that Toronto day.
**Latest available** includes subsequent observations. The full report records the cutoff in Report scope. An older value retained after a failed
refresh carries its original timestamp and a warning. Social rates require the
same observation. An explicit decrease, including a revision to zero, takes priority.
**Selected Period Performance** is the default on the unified page. It shows N/A for unsupported daily post measures.

Platform rows separate **Organic 3-second video views** for Facebook Page dates
from **Organic media views**, **Organic impressions** and **Organic reach**.
Post coverage and observation ranges describe the publication cohort separately.
A snapshot can contain no verified measurements. Sync attempts, last successes,
social measurements, website import coverage and export creation each have their
own fields. A newer import does not refresh an older social observation.

- Metric notes explain missing figures and flag decreases from the last observation
  on or before the selected end. Empty responses can reflect processing delays.
  Graph failures use numeric codes and controlled messages without upstream payloads.
- The GA4 channel and Shopify order imports each end on the previous completed day
  in the source time zone. Check the import intervals and latest attempts independently.
  A fully imported period with no matching unique tags cannot establish zero sales.
  Sessions require matching GA4 session and manual source, medium, campaign and content
  evidence. Same-day GA4 attribution is withheld when the start of the local day precedes
  publication. Eligible Shopify orders use last-visit tags, with existing exclusions.
  Do not combine these two purchase counts. A tag reused by a known ad creative
  cannot identify organic activity. See [channel attribution](CHANNEL_ATTRIBUTION.md).
  A previous Shop order remains unattributed to Instagram.

## Tracked products and genuine enquiries

In Organic Marketing, choose a Facebook or Instagram post and open **Tracked
product link**. Admins can register an Okoo product URL, optionally enter a
lowercase campaign slug and copy the saved URL. Share it on the corresponding
unpaid placement. Keep distinct links for ads. Variant and discount parameters
are retained. Use **Manual product enquiries** to record or update an anonymous
conversation reference. Keep a profile DM's post unknown unless supported.
Mark tests and owner activity. A confirmed unpaid conversation or verified organic
post referral counts once per platform and reference on the enquiry date.
An eligible order ID can be cross-checked but cannot create a sale. Readers see
counts only. This workflow sends no messages.

The tracking state distinguishes missing configuration, configured links with
no match, unavailable imports, ambiguity and verified outcomes. GA4 session,
product, cart, checkout and purchase counts are aggregate stages. They cannot
be joined into a customer journey from these reports. Shopify eligible orders
and current revenue are separate. See the [GA4 tag guide](https://support.google.com/analytics/answer/10917952)
and [traffic dimensions](https://support.google.com/analytics/answer/11242870).

## Diagnosing a refresh

In **Connections & Sync**, Meta Organic Ads refreshes Facebook. Shopify includes
GA4 attribution and commerce. Instagram has its own import panel. A service with
missing settings can skip a collector even when its worker process exits cleanly.
Check actual source results. The scheduled worker can have different configuration
from the API service. Match the enabled flags, IDs, version and credentials
on both services. Check the explicit missing setting names in the source status.
Missing non-ad evidence produces an incomplete Facebook insights result, even
when discovery works. A numeric post view total and a successful breakdown
response without a non-ad bucket leave post insights `partial`. The worker logs
the affected count and continues without failing the job for that gap alone.
The total stays diagnostic. A failed breakdown request, missing post data or
another collector failure still causes a nonzero exit. Keep credentials on the
backend and worker.

For Facebook verify the Page ID, token and `read_insights` and `pages_read_engagement`.
For a denied comments read, inspect Page access and
[`pages_read_user_content`](https://developers.facebook.com/documentation/development/permissions).
For Instagram verify the linked professional account and Facebook Login grants described
in the README. For website data check `CONTENT_GA4_PROPERTY_ID`, Google read access,
`CONTENT_GA4_TIMEZONE`, Shopify authorization and `COMMERCE_SYNC_ENABLED`.
Run the configured content worker and confirm that both successful intervals cover
the requested dates. Never extend coverage via a manual database edit.

## Reporting behavior

- Headline cards and daily charts cover source reporting dates. Publication counts use Toronto dates.
  The publication filter selects content independently of the platform summary. A post
  lifetime observation does not become daily activity.
- Comparisons align the preceding period by day. Deltas require complete dates and a
  positive prior baseline. Multiple properties, currencies, time zones or different
  visibility definitions cannot form an aggregate. No cross-platform reach is calculated.
- The web table and CSV share one projection. The table may hide empty columns.
  Content comparisons require three measured peers of the same platform, format,
  performance basis and age band. Missing values cannot generate recommendations.
- The report builder uses the end-date cutoff and the selected sources. Prior generated
  reports and visibility summaries are invalidated when the scope policy changes.

## Preserved tools and implementation

[Unified reporting](UNIFIED_REPORTING.md) covers the current Organic Marketing page.
`frontend/organic_report.py` renders the unified report. `backend/reporting.py`
uses the existing measurement adapters for report and AI evidence.
`frontend/organic_dashboard.py` retains the separate content review.
The main report uses one Excel or CSV ZIP download. The older tools retain
their standalone CSV controls outside this page.
`backend.metrics.previous_period`, `frontend.meta_daily_charts.COLORS`,
`frontend.facebook_analytics.page_rows` and content-detail renderers are reused.

`frontend/content_marketing.py`, `frontend/organic_summary.py` and
`frontend/facebook_analytics.py` accept optional shared dates. Existing callers retain
their original date controls. The dashboard's content-tools toggle retains campaign
associations, historical visibility reports, organic Page analytics, manual organic
Page editing, SEO details and UTM generation. Viewing reports never changes a snapshot.

## Regression checks

Run `python -m pytest -q` from the activated project environment. Set
`TEST_LOCAL_UI=1` to include the local demo servers. The focused coverage in
 `test_organic_scope.py`, `test_organic_refresh.py` and `test_organic_followup.py` checks both cutoff choices,
the rendered table and CSV bytes, the non-ad breakdown, independent Instagram
measurements, tracking conflicts and missing values.

The web API and scheduled worker have different environments. The web sync buttons skipped both Meta sources on December 25. Use the existing scheduled worker. At 04 UTC the hourly dispatcher checks at most eight recent objects per platform missing a first expanded metric attempt. Due age windows take precedence. Normal hourly runs do not rescan historical posts. The worker never follows arbitrary pagination URLs or activates ads.

