# Organic Marketing

The dashboard, summaries, content comparisons and exports share the scope checks in
`backend/organic_scope.py`. Apply the policy to each metric before computing rates,
trends or rankings. The raw API observations remain available for diagnostics.
A blank and a reason indicate missing evidence. A reported organic zero remains zero.
Mixed totals and unknown measurements are excluded from both performance scopes.
No database migration or historical rewrite is required.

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

The publication filter uses UTC. **Lifetime Performance** uses one observation per item.
**Through selected end date** is the default and uses the stored observation day.
Choose **Latest available** to include subsequent refreshes. Its CSV filename ends
in `-latest.csv`. **Selected Period Performance** leaves
daily post activity blank when only lifetime data exists. The API returns `latest_lifetime`
separately from `lifetime_snapshots`, which preserves the historical cutoff for other
reports. Use the observation time when comparing downloads. Identical observations on
the same day may share the earlier stored timestamp. The latest successful sync and
export generation time describe different events.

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

## Diagnosing a refresh

In **Connections & Sync**, Meta Organic Ads refreshes Facebook. Shopify includes
GA4 attribution and commerce. Instagram has its own import panel. A service with
missing settings can skip a collector even when its worker process exits cleanly.
Check actual source results. The scheduled worker can have different configuration
from the API service. Keep credentials on the backend and worker.

For Facebook verify the Page ID, token and `read_insights` and `pages_read_engagement`.
For a denied comments read, inspect Page access and
[`pages_read_user_content`](https://developers.facebook.com/documentation/development/permissions).
For Instagram verify the linked professional account and Facebook Login grants described
in the README. For website data check `CONTENT_GA4_PROPERTY_ID`, Google read access,
`CONTENT_GA4_TIMEZONE`, Shopify authorization and `COMMERCE_SYNC_ENABLED`.
Run the configured content worker and confirm that both successful intervals cover
the requested dates. Never extend coverage via a manual database edit.

## Reporting behavior

- Headline cards and daily charts cover source reporting dates. Publication counts use UTC.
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
associations, historical visibility reports, organic Page analytics, manual organic
Page editing, SEO details and UTM generation. Viewing reports never changes a snapshot.

## Regression checks

Run `python -m pytest -q` from the activated project environment. Set
`TEST_LOCAL_UI=1` to include the local demo servers. The focused coverage in
`test_organic_scope.py` and `test_organic_refresh.py` checks both cutoff choices,
the rendered table and CSV bytes, the non-ad breakdown, independent Instagram
measurements, tracking conflicts and missing values.
