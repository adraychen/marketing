# Organic Advertising reporting

The Organic Marketing navigation opens the redesigned Organic Advertising dashboard.
It uses the existing Streamlit application, authenticated content endpoints, content
catalog, daily metrics, Facebook Page analytics and lifetime observations. No database
migration, historical rewrite, new integration, or Paid Advertising code change is required.

## Reporting behavior

- Platform radio: All Organic, Facebook, Instagram, Reddit, Shopify Blog.
- Shared 7/30/90/custom dates, with the preceding equal-length period. Activity is
  filtered by source reporting date; publication counts use UTC publication dates.
- Older content remains eligible for current activity. Publication counts describe
  the imported catalog, not a guaranteed complete inventory of everything published.
- Organic Performance contains six headline cards and a platform table. A card with
  one supported contributing scope uses that scope (shown in its help); incompatible
  visibility definitions and overlapping attribution scopes are not added together.
- Performance Overview, content table, daily charts and their CSV exports follow the
  selected content. The platform summary continues to describe the platform filter.
- Plotly uses Paid's colors and chart styling. Previous dates align by ordinal day,
  retaining original dates in hover. Missing dates stay null; explicit zeros stay zero.
- Deltas require every day in both periods and a nonzero baseline. Content aggregates
  with multiple items do not show deltas because per-item completeness is not proven.
  Facebook Page organic-video deltas can use complete daily Page coverage.
- Reported totals may cover only some dates/items. Partial status and captions identify
  this limitation. Properties/time zones/currencies with conflicting scopes are not summed.
- Missing social engagement, reach, saves and outbound clicks stay unavailable. No
  reach is summed, lifetime totals are not transformed into daily values, and no
  cross-platform social engagement rate is calculated.

## Current metrics

| Platform | Period metrics supported by existing imports | Limitations |
|---|---|---|
| Facebook | Organic 3-second video views at Page scope; Page-wide net follows; GA4 landing sessions and purchases for verified unique organic content tags | Page views are not individual-post metrics. Net follows can reflect paid and unpaid exposure. Post views/interactions/clicks remain lifetime observations in details. Per-post reach and daily interactions are unavailable. |
| Shopify Blog | Search Console organic search impressions/clicks; GA4 organic-channel article landing sessions, engaged sessions and engagement rate | Search clicks are not social outbound clicks. GA4 organic engagement rate uses engaged landing sessions / landing sessions. Channel-level purchases are not imported. |
| Instagram | Imported publication count if a content catalog becomes available | No Instagram organic content integration currently connected. Meta Ads data is not substituted. |
| Reddit | Imported publication count if a content catalog becomes available | Existing Reddit Ads integration does not provide organic post data. |

All-source article views, landing sessions and GA4 purchases remain in a separate
website-context section and the detailed article report. They may include paid traffic
and are excluded from organic headline metrics. Facebook and blog sessions can overlap
and are not summed. GA4 purchases are not canonical Shopify orders or proof of causality.
Broad destination-page Facebook referrals are not credited to individual posts.

## Preserved tools and implementation

`frontend/organic_dashboard.py` supplies the new composition and Plotly comparison
charts. `frontend/organic_data.py` holds pure filtering/measurement adapters.
`frontend/app.py` routes only the organic branch to the new page.

The existing `frontend.views.table` provides sorting, horizontal scrolling and UTF-8
CSV downloads; Streamlit metric cards and radio controls retain the Paid presentation.
`backend.metrics.previous_period`, `frontend.meta_daily_charts.COLORS`,
`frontend.facebook_analytics.page_rows` and content-detail renderers are reused.

`frontend/content_marketing.py`, `frontend/organic_summary.py` and
`frontend/facebook_analytics.py` accept optional shared dates. Existing callers retain
their original date controls. The dashboard's content-tools toggle retains campaign
associations, historical visibility reports, Page analytics, manual observation editing,
SEO/indexing details and UTM generation. Individual article/post details are also
available directly below the content table.

Reads use the existing per-item endpoint for each period. This avoids backend changes
but large catalogs require more requests. No writes or syncs occur when filters change.
Existing authorization and manual-observation edit permissions remain in force.

## Validation and operational limits

Tests in `tests/test_organic_dashboard.py` cover platform/content filtering, old-content
activity, missing versus zero, multiple properties, unique-tag deduplication, exclusion
of paid/mixed traffic, lifetime-versus-period separation, error status, CSV scope,
daily gaps, previous-date alignment and period requests. Existing content, Facebook,
organic, export and paid regression tests are also exercised.

No live permissions were changed or verified. Source status exposes current import
errors; existing Facebook tools expose metric-specific API availability. Actual values
depend on successful imports and existing Meta/GA4/Search Console access. Deployment
and authenticated production validation are separate from local implementation.

Local validation: 68 tests passed, 2 database-dependent tests skipped, and 3 existing
render tests deselected with `-k 'not render'`. The new dashboard's actual Streamlit
widget test passed, including Facebook and Shopify content selection, opening the
preserved tools, shared date controls, and avoiding duplicate download widget keys.
That widget test was rerun successfully after the final UI adjustment. `git diff
--check` passed. No production sync or database test credentials were used.
