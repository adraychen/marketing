# Okoo Marketing Dashboard · Stage 1

**Production reporting · December 19, 2026** — [4d94be2](https://github.com/adraychen/marketing/commit/4d94be2859576b17926037e2561b1e6e16835ca4) is the verified release for Meta Ads, Facebook Ads, Instagram Ads and Organic Marketing. Start with the [December 19 production verification](UNIFIED_REPORTING.md#production-verification) for the migration status, code map, date ranges, export checks and remaining limitations. Each page has one **Download Full Report** control for Excel or CSV ZIP.

**Maintaining Overview?** Start with the [Overview 3 handoff](OVERVIEW.md) for the production baseline, source files, migration and verification checklist.

Organic Content Performance defaults to **Published during selected dates** (UTC). Choose **All publication dates** to include older content. The filter applies to the content selector, table and CSV; platform activity above remains period-based. Lifetime observations are never substituted for selected-period activity.

Instagram posts/carousels/Reels use the existing organization-scoped content catalog and lifetime snapshot storage. Before enabling the importer, apply `supabase/migrations/20261210000100_instagram_content.sql`, which extends the source constraint without changing existing rows or RLS. Deploy the API, frontend and content worker together. Set `CONTENT_META_PAGE_ACCESS_TOKEN` (Facebook Login token with `instagram_basic`, `instagram_manage_insights`, and the required Page access) and `CONTENT_INSTAGRAM_ACCOUNT_ID` on the API and worker. If the account ID is omitted, discovery requests the configured Facebook Page's `instagram_business_account`. An optional distinct CONTENT_INSTAGRAM_ACCESS_TOKEN is used when the Page token is absent or profile or discovery access is denied. No tokens belong on the frontend.

Set `CONTENT_INSTAGRAM_SYNC_ENABLED=true` on the worker after authorization to include Instagram in its scheduled run. An organization admin can also use **Connections & Sync → Instagram content and repost imports → Sync Instagram posts and Reels**. Each metric is requested separately. Complete authorization failures retain prior snapshots. The organic view includes verified media views, likes, comments and total interactions. Reach, standalone saves, shares and watch time remain in diagnostics. See [Meta media insights](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights) and [authorization requirements](https://developers.facebook.com/documentation/instagram-platform/insights).

**Lifetime Performance** defaults to the last observation through the selected end date. Choose **Latest available** to include later refreshes. Website attribution always uses the selected dates. See [Organic reporting](ORGANIC_DASHBOARD.md) for metric definitions, coverage, source errors and refresh instructions. Update the frontend, API and content worker together to enable current observations and the Facebook organic views breakdown. Before deploying product links and the manual enquiry log, apply `supabase/migrations/20261215000100_organic_followup.sql`. Check the reporting version on Streamlit and API health after deployment.

Paid overview now separates Facebook Ads and Instagram Ads using the existing Meta publisher-platform import. Other returned placements remain visible. Headline totals retain the combined Meta snapshot so breakdown rows cannot double count spend. Missing breakdowns remain unavailable. In Meta Ads, the Delivery platform selector filters cards, previous-period comparisons, campaign performance and daily ad charts; the platform summary has a CSV download and is included in report exports. Cross-source campaign evaluation remains available under All Meta placements because Shopify/GA4 campaign outcomes are not assigned to Meta placements.

Deploy the frontend changes. If platform data is unavailable, ensure the existing `supabase/migrations/20261117000100_meta_platform_delivery.sql` migration has been applied, then sync Meta Paid Ads for the desired dates. No new credentials or new migration are introduced by this display change.

A local Streamlit workspace for Google Ads reporting and unpublished responsive search ad revisions. FastAPI handles authentication, imports, authorization, and draft storage. The six views share the same models in demo and live mode.

## Run the demo

From the `marketing_dashboard` directory, install Python 3.11 or later and create a virtual environment. These commands are for Windows PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Run these in two terminals from the same directory.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

```powershell
.\.venv\Scripts\python.exe -m streamlit run frontend/app.py --server.address 127.0.0.1
```

Open [the local dashboard](http://127.0.0.1:8501). Start at Overview and open Paid Advertising → Google Ads for the synthetic account dashboard, Weekly Review, Campaigns, and Ad Content. Keywords and Drafts are under Ad Content. Facebook and Shopify Blog are under Organic Marketing. Connections & Sync is in the sidebar. Demo mode requires no credentials. Its revisions persist in the SQLite file named by `DEMO_DB`; use it as a local, shared sandbox.

## Configure Supabase

ChatGPT Ads reporting setup is documented in [CHATGPT_ADS_SETUP.md](CHATGPT_ADS_SETUP.md). It uses an Advertiser API key stored only on the backend and sync worker, with a dedicated reporting migration.

1. Create a Supabase project. Apply [the versioned migration](supabase/migrations/20261105000100_stage_one.sql) as the database owner through the SQL Editor or your Supabase CLI workflow.
   For an existing unprefixed Stage 1 database, the legacy upgrade script is absent from this checkout. Review the installed schema and plan a data-preserving migration before applying fresh-install SQL.
2. Create an email/password user under **Authentication → Users**. Copy their User UID. Run the following in the SQL Editor, replacing the two placeholders with the organization's name and the user's UUID. Copy the organization ID returned by the query.

   ```sql
   with created as (
       insert into public.marketing_organizations (name)
       values ('Your organization name') returning id
   )
   insert into public.marketing_memberships (organization_id, user_id, role)
   select id, 'YOUR-SUPABASE-USER-UUID'::uuid, 'admin' from created
   returning organization_id;
   ```

   To add another user, insert a membership with their UUID and the same organization ID. Use the `member` role for reporting and draft access and `admin` for Google Ads connection and manual synchronization.
3. In the backend environment, set `DASHBOARD_MODE=live`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and `DATABASE_URL`. Get the database URI from **Connect** using the direct connection or session pooler. Use TLS with `sslmode=require` at minimum. The backend uses the database owner credentials for imports and checks Supabase Auth identity and organization membership before accessing application data. The browser never receives those database credentials. Authenticated Data API readers are scoped by RLS, and integration credential references are backend-only.
4. Restart both processes and sign in. When running separate hosts, set `BACKEND_URL` on the Streamlit host and use TLS on both exposed services. Give the frontend process only its frontend settings in deployed environments.

[Supabase Auth](https://supabase.com/docs/guides/auth) · [Database connections](https://supabase.com/docs/guides/database/connecting-to-postgres)

## Connect Google Ads

1. Enable the Google Ads API in the Google Cloud project that owns the backend's Google service account. Request production-account access on the Google Ads API overview in Cloud Console if the project only has Test access. Google Ads API v26 uses the project's access level.
2. Create a Google service account and grant its email **Read-only** access under **Admin → Access and security** in the advertising account or its manager. For a local deployment, store the service-account JSON outside the repository and set `GOOGLE_APPLICATION_CREDENTIALS` to its absolute path. Restrict file access to the backend and scheduled worker. Google Auth uses Application Default Credentials.
3. Set `GOOGLE_ADS_ORGANIZATION_ID` to the UUID from Supabase. This deployment has one backend Google identity and maps it to one organization. If needed, set `GOOGLE_ADS_MANAGER_ID` to the directly accessible manager's 10 digits to limit which manager hierarchy is traversed. Directly accessible advertiser accounts are also discovered.
4. Restart the backend. As an organization admin, open **Connections & Sync → Google Ads → Connect a Google Ads account**. Select **Discover accessible accounts**, choose an account, and select **Connect account**. Select the connected account and choose **Sync Google Ads data**. Check the latest result and record counts on the same page.

[Google Ads API access](https://developers.google.com/google-ads/api/docs/api-policy/developer-token) · [Google service accounts](https://developers.google.com/google-ads/api/docs/oauth/service-accounts) · [v26 release notes](https://developers.google.com/google-ads/api/docs/release-notes)

### Schedule imports

Use Windows Task Scheduler to run a daily task under an identity that can read the backend configuration and Google credentials. Set **Program/script** to the absolute path of `.venv\Scripts\python.exe`, **Add arguments** to `-m backend.jobs`, and **Start in** to the absolute `marketing_dashboard` directory. Run the task once on demand and confirm success under **Connections & Sync → Google Ads**. On other hosts, call the same module from cron or your job runner.

A first import defaults to 180 days and subsequent runs refresh 30 recent days, filling any gap after an outage. Both windows are configurable. Dates use the advertising account's timezone. A transaction applies the import and replaces stale daily rows for the refreshed range after all Google reads succeed. Account-level advisory locks serialize manual and scheduled runs. Incomplete runs retain the prior successful snapshot.

## Architecture and boundaries

- `frontend/` contains the six Streamlit views, interactive Plotly charts, and an HTTP client.
- `backend/` contains FastAPI routes, Supabase Auth verification, metrics, and draft validation.
- `backend/connectors/` contains the connector interface, Meta and TikTok placeholders, and the Google Ads v26 REST adapter using GAQL and Google Auth. The adapter allows account discovery and reporting calls.
- `backend/repositories.py` and `supabase/migrations/` handle persistence, tenant isolation, and stable account-scoped upserts.
- Reporting is account-by-account in the account currency. Spend uses Google cost micros. Conversion rate uses ad interactions. Value and ROAS use Google-attributed conversion value, with missing values left blank. Date presets use completed account days, and comparisons require coverage for both periods.
- Responsive search ad editing supports one active revision per imported ad. The editor preserves asset order and checks counts, lengths, duplicates, destination URLs, and pin positions locally. Google editorial policies, customizer substitutions, and destination checks are outside local validation.
- Expanded text ads are displayed read-only. Other ad types display available identifiers and final URLs. Performance Max asset groups and search terms are outside this implementation, and Google may omit low-volume search queries. Reported conversion value is Google Ads attribution and is not reconciled to Shopify orders.

## Weekly performance review

Open **Weekly Review** after selecting an ad account. It defaults to the latest seven completed account days and compares them with the preceding seven days. Campaign, keyword, and search-term breakdowns rank changes in spend, conversions, or conversion value. The review shows current imported settings as context. It holds recommendations until both periods are covered, uses minimum activity thresholds, and flags delayed conversions. Keyword and search-term tables include ad group names when available. Search-term coverage is limited by Google's reporting.

The evidence and ranked checks run without an AI key. To enable optional AI campaign analysis in live mode, set `GROQ_API_KEY` in the FastAPI host environment. The default model is `openai/gpt-oss-120b`. If `GROQ_REVIEW_MODEL` is already set, update it to use 120B. In Weekly Review, organization admins can choose an analysis focus and click **Generate AI analysis**. Each click sends aggregate metrics and anonymized campaign evidence to Groq, subject to the account's rate limits and billing plan. Campaign names, account identifiers, ad content, and search-query text stay in the dashboard. Run a Google Ads sync after deployment to import current bidding strategies for comparison.

The AI summary requires at least 20 campaign clicks in each of the two weeks. Low-traffic reviews still show the reported metrics and breakdowns. The threshold is a minimum for AI interpretation, rather than a statistical significance test.

[Groq API keys](https://console.groq.com/keys) · [Groq rate limits](https://console.groq.com/docs/rate-limits)

## Content Marketing pilot

Apply [the additive migration](supabase/migrations/20261106000100_content_marketing.sql) to the Supabase project that already has the prefixed Stage 1 schema. Apply it before deploying the new backend. The migration creates organization-scoped `marketing_content_*` tables and does not alter the Google Ads tables.

Create a separate Render Cron Job from this repository. Use `pip install -r requirements.txt` to build and `python -m backend.content_jobs` to run. A daily schedule such as `0 20 * * *` runs at 20:00 UTC, after typical prior-day GA4 processing for Toronto. Keep the existing Google Ads cron job on its current command.

| Job setting | Value |
| --- | --- |
| `DASHBOARD_MODE`, `DATABASE_URL` | `live` and the existing Supabase database URI |
| `CONTENT_ORGANIZATION_ID` | The organization UUID already used for Okoo Marketing |
| `CONTENT_SHOPIFY_SHOP` | The store's canonical `.myshopify.com` hostname |
| `CONTENT_STOREFRONT_URL`, `CONTENT_SHOPIFY_BLOG` | Defaults to `https://okoostore.com` and `journal`. Use the verified storefront origin. |
| Shopify authorization | An existing offline Admin token in `CONTENT_SHOPIFY_ACCESS_TOKEN`, or `CONTENT_SHOPIFY_CLIENT_ID` and `CONTENT_SHOPIFY_CLIENT_SECRET` for an eligible installed app owned by the same Shopify organization. Requires content read access. The job acquires a short-lived token for the latter configuration. |
| `CONTENT_GA4_PROPERTY_ID`, `CONTENT_GA4_TIMEZONE` | Numeric GA4 property ID and its reporting timezone, defaulting to `America/Toronto` |
| `CONTENT_GSC_SITE` | Exact Search Console property identifier, such as `sc-domain:okoostore.com` if that property is verified |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to an existing Google credential file on the cron service with read access to the configured GA4 and Search Console properties. Google Ads access alone is insufficient. |
| `CONTENT_META_PAGE_ID`, `CONTENT_META_PAGE_ACCESS_TOKEN` | Numeric Facebook Page ID and existing token with Page content and Insights read access |
| `CONTENT_META_API_VERSION` | Defaults to `v26.0`. Confirm that version and the metric set against the Okoo Page before relying on the numbers. |

Configure only the sources you can authorize. Keep secrets in Render. A successful Shopify discovery seeds **Citizen Eco-Drive vs Automatic** using the published Journal article. A Facebook post joins the pilot when its attachment resolves to the article path and carries the exact source, medium, and campaign tags. Unassigned content appears under **All discovered content**. Product and Google Ads associations are explicit. Populate them only after confirming the Shopify product GID or Google Ads account and campaign resource. They are displayed as related entities rather than credited conversions.

Trigger the job once and check **Connections & Sync → Shopify** and **Connections & Sync → Facebook**. Compare the article's views, tagged landing sessions, and Google Search clicks to the source reports using the same dates. The first run looks back up to 90 days, bounded by publication date. Subsequent runs refresh 14 GA4 days and 7 finalized Search Console days, filling gaps after missed runs. Use `python -m backend.content_jobs --backfill` for a bounded replay after connecting a new Facebook link to an older article. Meta history starts with the first observation. Blank metrics indicate unavailable values, and lifetime observations are never summed.

The pilot measures purchases recorded in sessions that began on the article. Validate the live Facebook link, GA4 checkout continuity, and purchase event parameters before using revenue to judge the campaign. Page discovery and reporting read from the providers. Publishing stays in Shopify and Facebook.

[Shopify access tokens](https://shopify.dev/docs/apps/build/authentication-authorization/access-tokens) · [GA4 reporting API](https://developers.google.com/analytics/devguides/reporting/data/v1/quickstart) · [Search Console API](https://developers.google.com/webmaster-tools/v1/searchanalytics/query) · [Render cron jobs](https://render.com/docs/cronjobs)

## Connections & Sync

| Platform | Select an account | Refresh data | Check the result |
| --- | --- | --- | --- |
| Google Ads | Choose a connected ad account. Admins can discover and connect more accounts. | Select **Sync Google Ads data** as an admin, or use the scheduled Google Ads job. | See the latest run and counts for campaigns, ad groups, ads, keywords, search terms, and performance. Earlier runs are listed below. |
| Facebook | Select a Page with imported content. The selection shows that Page's published item count. | The Render content job uses the Page configured by CONTENT_META_PAGE_ID. Trigger that job in Render for an on-demand run. | See posts, post insights, and Page insights, including record counts and any permission warnings. |
| Shopify | Select a store with imported content. The selection shows that store's published item count. | The same Render content job uses the store configured by CONTENT_SHOPIFY_SHOP. | See article discovery, GA4 article performance and traffic, Search Console performance, and indexing results. |
| TikTok Ads | View the advertiser configured for the current organization. | In **Campaigns → TikTok Ads**, choose dates and select **Load TikTok report**. | See the loaded report in Campaigns and its date range and record count in Connections & Sync during the same session. |

Facebook and Shopify run status is recorded per source and organization. To change which Page or store the job imports, update its Render environment. Selecting a Page or store in the dashboard changes the content shown in the account summary.

**No data returned** means a successful run returned zero records for that data source. **Permission needed** means the provider denied access to some or all requested data. Check **Details** for the provider message and **Records** for what was saved.

For TikTok Ads, set TIKTOK_ADS_ORGANIZATION_ID, TIKTOK_ADS_ADVERTISER_ID, and TIKTOK_ADS_ACCESS_TOKEN on the FastAPI backend. Each backend deployment supports one configured TikTok advertiser for the specified organization. Store the access token as a secret with reporting access.

## Overview

Overview calls `GET /orgs/{org}/overview?start=YYYY-MM-DD&end=YYYY-MM-DD`. Both bounds are inclusive. The last 30 completed Toronto dates are selected by default. Choose 7, 30, 90 or custom dates. Lifetime omits start and reads from the earliest retained fact or import window. Detail links carry up to 366 days. One read-only snapshot supplies the page without contacting source APIs. The synchronization panel separates stored history, selected-date coverage and the latest attempt. Ads use account dates, with UTC days for Reddit.

The order import window bounds confirmed empty days. A wider selection still includes stored eligible orders and flags partial coverage. Storewide GA4 sessions use the daily store report once. Blank dates are gaps. Comparisons require both equal-length periods to be covered. Spend uses CAD Google campaigns, unbroken Meta ads including boosts, Reddit base observations and connected ChatGPT Ads. Meta placement rows must reconcile by ad and day before display. Hover over spend for sub-cent precision. Blended cost divides spend by eligible store orders only with compatible coverage. Platform attribution stays separate.

Shopify online store conversion divides checkout-completing sessions by sessions across all selected days since store creation. Apply `20261216000100_shopify_sessions.sql`, verify `read_reports` on the worker’s Shopify app, then enable `SHOPIFY_SESSIONS_ENABLED=true` on that worker for future imports. This optional ShopifyQL step appends missing dates under a unique shop/day key. Any conflicting prior values remain untouched and trigger review. The dashboard withholds the rate on missing days or a zero denominator.

Organic content counts unique publications in Toronto. Social metrics use the latest independently verified lifetime observations through the selected end. Engagement divides summed interactions by summed views over matching observations only. Partial cohorts show coverage. Facebook combined totals are explicitly labeled. Tagged GA4 visits can come from older posts. The optional boost comparison in Organic Marketing uses matching media IDs and adds no costs.

Organic Marketing requires verified organic scope per measurement. Facebook post views use only the explicit non-ad segment. Page video views have a separate definition. Website attribution requires eligible organic evidence. See [Organic reporting](ORGANIC_DASHBOARD.md) and [channel attribution](CHANNEL_ATTRIBUTION.md) for exact rules.

For a product, select one Facebook or Instagram post under Organic Marketing and open Tracked product link. Register and copy the link, then use Manual product enquiries for genuine questions. For other placements use the existing UTM Link Builder. Select a known item or enter an identifier for new content. Draft links remain in the current session. Use the canonical URL for internal blog links, then publish the tagged link manually where the placement supports clicks. Existing Facebook-to-article associations come from discovered links.

Paid Advertising includes a Meta Ads placeholder and exposes TikTok reporting when configured. Facebook organic sync uses the existing Page token on the content cron. A paid Meta connection will require separate access to the ad account. The current Shopify connector imports articles. Canonical purchase reporting will require separately verified order access, an order eligibility policy, and a deduplicated order-level attribution store. GA4 and Search Console continue using the existing read credentials and content sync job. The content job now requests GA4 product view events, add-to-cart events, and checkout starts for article landing sessions and Facebook-tagged landing sessions. These are event counts. Use GA4 to verify the existing events and campaign dimensions before relying on purchase counts. Rerun the content job to populate the new fields for its refresh window. No additional storefront tag is required by these views.

- **Shopify orders** require an installed app with authorized read access to orders. Confirm the granted scopes before adding an importer. Shopify typically limits order access to the last 60 days unless the app also has approved access to older orders. See the [Shopify Order API](https://shopify.dev/docs/api/admin-graphql/latest/objects/Order).
- **Meta paid** needs a dedicated, server-side ad-account credential. Grant read access to the intended ad account and verify ads_read with a read-only Insights query before using any metrics. The existing Page credential serves organic content.
- **Facebook post outcomes** require a unique imported content match. GA4 session and manual tags must agree. Shopify uses the last recorded visit for eligible orders. Shared destination pages cannot establish organic attribution.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The default suite uses mocked external services and a temporary SQLite database. Set `TEST_LOCAL_UI=1` to start both demo servers on temporary loopback ports and exercise the six Streamlit pages. Set `TEST_DATABASE_URL` to a migrated disposable Supabase database owner URI for the PostgreSQL/RLS test. For the live connectivity test, configure Google credentials and set `TEST_LIVE_GOOGLE_ADS=1`. That test discovers accounts and reads campaign metadata.


## Commerce outcomes and report controls

Apply `supabase/migrations/20261111000100_commerce_metrics.sql` to the same Supabase database used by the API and content cron. For Overview also apply `supabase/migrations/20261217000100_order_attribution.sql`. The attribution table is restricted to server access. Deploy the backend, frontend, and cron code together.

On the existing Shopify app, verify installed `read_orders` access before enabling order imports. Article read access alone does not grant order access. The connector reuses `CONTENT_SHOPIFY_ACCESS_TOKEN` or the existing client credentials. It does not change permissions. Shopify may impose additional restrictions on customer journey fields. No customer names, addresses, or emails are imported.

On the Render content cron, set `COMMERCE_SYNC_ENABLED=true`. Reuse its existing Shopify and Google service account configuration, numeric `CONTENT_GA4_PROPERTY_ID`, and `CONTENT_GA4_TIMEZONE` matching the GA4 property. Run `python -m backend.content_jobs`. Check `shopify_orders`, `shopify_attribution` and `ga4_store` independently. Shopify attribution uses `read_reports` for ShopifyQL and permitted order journey fields. Failures are recorded separately in Connections & Sync and commerce coverage. Apply the migration before enabling the flag.

The import pages through all accessible orders before the current store day. With standard access it certifies up to 59 complete days per run. With `read_all_orders` and a known shop opening date it starts coverage at opening. Adjacent or overlapping windows in the same timezone extend retained coverage. Orders are grouped by creation date in the store timezone. Eligible orders are non-test, non-canceled, currently PAID or PARTIALLY_REFUNDED. Fully refunded orders are excluded. Revenue uses Shopify current total shop money, including tax and shipping adjustments, and stays in the original currency. This is not a lifetime sales or payment-date accounting report. Older orders remain available. Empty dates outside verified coverage are unknown.

[Sales by Marketing Channel](CHANNEL_ATTRIBUTION.md#overview-sales-by-marketing-channel) uses Shopify last non-direct click where available, then last-visit evidence. Orders without usable evidence remain in Unattributed. Detailed organic and campaign reports retain their own UTM matching requirements. Google Ads conversion totals, GA4 purchases, and Shopify orders are separate measures and must not be added together. GA4 ecommerce tracking must be verified independently even when sessions import successfully.

Overview shows stored positive subtotals with a warning when coverage is partial. Missing data alone cannot establish zero. Imports over 48 hours old are flagged. GA4 storewide rows include sessions, product views, add-to-carts, checkouts, purchases, and purchase revenue by session source, medium, and campaign. Thresholded or incomplete reports preserve the previous import.



## Report builder selection flow

Reports & AI Insights uses one scope for selection, preview, and export. The report UI requires no new database migration or credentials.

1. Choose Custom period with inclusive dates, or Weekly report with one week-ending date. A week ending November 10 covers November 4-10. Optional comparison covers the preceding equal-length period, October 28-November 3. There is no independent Weekly Review date.
2. Select source checkboxes: Google Ads, Facebook Organic, Facebook Paid Ads, Shopify Blog, Shopify Store Results, and TikTok Ads. All remain visible with status. Facebook paid and TikTok start unchecked. Selected unavailable sources generate warnings rather than zeros.
3. Select campaign and content checkboxes grouped by source and Google Ads account. Every discovered item starts selected. Each group has Select all / Clear all. Turning off a source excludes its items while retaining their checkbox state. Reports cover all connected Google accounts without the old sidebar account selector. TikTok lists campaigns only when its configured connection returns data for the dates.
4. Only three optional details remain: saved ad drafts, AI interpretations and recommendations, and sync status/data availability details. Available performance, settings, search, and creative/SEO metadata are automatic. Saved drafts are Google Ads revisions where supported. Exporting uses existing matching weekly AI results, does not request new AI analysis, and flags unsupported scopes. Account-wide AI results are excluded for campaign subsets.
5. Review dates, sources, selected item counts, optional details, and warnings, then Generate report. Download Markdown or a ZIP with full CSV tables. Changing selections invalidates the old download.

Google campaign descendants, performance, and drafts are filtered by selection. Only selected organic items are retrieved. Facebook Page-wide totals are omitted for post subsets. Storewide Shopify/GA4 outcomes remain a separate storewide selection. Previous-period sections are labeled explicitly. Detailed sync history can be excluded, but coverage and missing-value warnings remain.


## Meta paid advertising

Paid Meta reporting is implemented as a separate read-only integration from organic Page Insights. Follow [META_PAID_ADS_SETUP.md](META_PAID_ADS_SETUP.md) for the migration, backend/cron environment variables, token expiry, verification, and data definitions. The existing content cron imports the configured paid account daily. Use Connections & Sync > Meta Paid Ads for manual sync, Paid Advertising > Meta Ads for campaign/creative review, and Facebook Paid Ads in the report builder. No live credential or production migration is applied by these code changes.

## Campaign evaluation

Meta campaign performance and exports include a source-labeled funnel, product-landing ecommerce outcomes, Shopify UTM order attribution, tracking diagnostics, profitability estimates, and evidence-based recommendations. Optional AI interpretation uses the existing Groq integration. Follow [CAMPAIGN_EVALUATION.md](CAMPAIGN_EVALUATION.md) for the additive migration, optional product/cost permissions, detailed-sync flag, formulas, and attribution limitations. Active campaigns and budgets are never modified.

## Dashboard and exported metrics

Paid overview includes Spend, Impressions, Clicks, CTR, Avg. CPC, Conversions and Data status. Conversions mean Google Ads conversions, Meta website purchases, or ChatGPT goal conversions respectively; do not sum them across platforms or treat them as unique Shopify orders. Exports include corresponding platform dashboard-metric tables, with currency and coverage status. Ratios in exports are fractions.

Organic Marketing separates Shopify Blog from Facebook and Instagram. Shopify Blog shows organic GA4 article views and landing sessions alongside Search Console clicks and impressions. Organic social performance excludes combined totals, including those from posts published during a period with no ad spend.

Exports reuse the article-table aggregation and include the Facebook lifetime cohort summary. Export selections still apply: match dates, accounts, campaigns and content to compare with the dashboard. Missing data stays unavailable, and incomplete coverage is not silently filled with zeros. Existing detailed evidence remains in exports. These display/export changes require deployment but no database migration.

## Reddit Ads

Reddit Ads is integrated into the paid overview, Paid Advertising, Connections & Sync, and report exports using the stable v3 read-only API. It reuses shared account/campaign/ad metadata and adds nullable daily observations plus encrypted private OAuth storage. See [REDDIT_ADS_SETUP.md](REDDIT_ADS_SETUP.md) for migration, adsread authorization, six-hour cron configuration, metrics, attribution and validation requirements. Live Reddit access is not verified until the account is authorized and synced.

Paid Advertising: Google Ads Dashboard offers an All campaigns / individual campaign selector. Cards, previous-period comparisons, daily charts and the campaign summary follow this selection. Google cards use three columns; paid metric values wrap rather than truncate. Other paid platforms retain their campaign filters. Report exports retain their existing explicit campaign selections and attribution definitions.

### Google Ads campaign budget and search diagnostics

Apply `supabase/migrations/20261120000100_google_search_lost_is.sql` in Supabase **before deploying** the updated backend. Then sync Google Ads for the reporting dates to backfill the two nullable lost-impression-share fields. No advertising settings or budgets are changed.

Paid Advertising campaign performance and report exports include current average daily budget, shared budget identity, reported daily spend range, daily Search lost IS (budget/rank) ranges and coverage counts, plus reported search-term conversion subtotals. Expand the daily diagnostics and search-term sections for individual observations. Report exports include search-term detail when the existing search-terms option is selected.

Lost IS percentages are not additive: the summary shows a daily min–max range, not an estimated selected-period average. The Google sentinel 0.9001 displays as >90%; missing values remain unavailable. Definitions: https://developers.google.com/google-ads/api/reference/rpc/v24/Metrics

Budgets are latest imported settings, not historical observations. Shared budgets cannot be treated as each campaign's allowance. No historical utilization ratio is fabricated. To measure historical budget consumption exactly, dated budget changes and shared-pool spend would be required.

Search terms are Google's disclosed subset. Their conversions use configured Google Ads goals and cannot establish checkout starts. Checkout measurement requires an existing begin_checkout conversion action with action-category reporting (or a verified GA4 mapping); the current collector does not retrieve action-specific search-term conversions. Do not create duplicate conversion events or interpret general conversions as checkouts. No automated relevance judgments are produced.

Google Ads campaign summary, daily diagnostics and search-term tables provide an explicit Download table as CSV button. Files use the selected campaign/date scope, date-stamped filenames and UTF-8 with BOM for Excel. Downloads do not trigger a Streamlit rerun.

### Unified Connections & Sync

Use the always-visible platform checkboxes to select one or multiple platforms, or check All, then run Sync selected platforms. Unchecking All clears the selection; unchecking an individual platform clears All while retaining the other selections. Google Ads includes all connected Google accounts. Meta Organic Ads is the display name for the existing Facebook Page/post collectors; it does not imply Instagram access. Shopify includes its existing GA4, Search Console and commerce collectors. TikTok remains on-demand reporting only and is explicitly skipped by batch sync.

The all-platform table includes scheduled and manual source results, counts where stored, timestamps and warnings/errors, plus CSV download. Unknown counts are not zero. Last-success timestamps for paid sources are limited to the history returned by their existing status endpoint. Google account discovery remains under Manage connections for adding accounts; reconnecting existing accounts is unnecessary.

Deploy both backend and frontend. No new migration is required for this page. On-demand Meta Organic Ads/Shopify imports require the same CONTENT_* configuration, credentials and existing feature flags on the **API service** as on the content cron service. Credentials stay server-side. `/orgs/{org}/content/sync?source=facebook|shopify` requires an organization admin and an exact configured CONTENT_ORGANIZATION_ID match; it shares the scheduled collector's advisory lock. The normal cron command continues to collect all its configured sources. One platform's request failure does not prevent the other selected platforms from being attempted.

Session renewal retains credentials during temporary network, rate-limit and server failures. A Retry button lets users recover without signing in again. Definitive authentication rejection clears the session; API 401 responses attempt renewal and one replay first. Tokens remain in Streamlit session memory, so browser reloads, new sessions and frontend restarts can still require sign-in. No credentials are persisted to browser storage by this change.

The Meta Paid Advertising page shows only campaigns whose latest imported effective status is ACTIVE (falling back to status when effective status is absent). Cards, campaign details, charts and page exports follow that selection. Ad chart selection resets when the available ad IDs change, avoiding stale selections from archived duplicates. Historical records remain stored.
