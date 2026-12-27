# Facebook engagement · v26.0

## Primary reporting and maintenance · December 26, 2026

Use [primary.py](backend/primary.py) to project standard tables, downloads and AI evidence. Keep raw snapshots and technical evidence intact. No recurring CSV upload or refresh is required. The optional importer retains timestamps, validation and reversal. Historical fallbacks are labeled. Treat genuine synchronization failures separately.

Use combined Facebook reactions or all-surface Instagram likes plus the corresponding comments for Interactions. Engagement Rate uses matched positive view denominators and is expressed in percentage points. Overview formats the equivalent fraction as a percentage. Preserve zero, disclose sample coverage and withhold incompatible rates. Exclude shares, saves, organic-only response, organic reach and inferred Instagram paid views. Keep individual ad account reach separate from combined totals.

Release 008062a passed 32 targeted tests. The production lifetime CSV ZIP contained 32 publications and 10 reels. Instagram had 8/8 matched publications. Facebook had 12/24 historical pairs and 10/24 matched rates. Do not infer full coverage from independent counters. The Overview renderer must refresh both imported column definitions and table code in long-running sessions.

Pending at cleanup time: check the first eligible Facebook checkpoint for reactions and comments in one snapshot. Empty scans do not qualify. Inspect the next daily Shopify legacy sessions run separately from the verified human-session feed. A clean run without a revision does not exercise revision handling.

## Audience response and Viewers · December 26, 2026

Use [audience_response.py](backend/audience_response.py) for the Organic Marketing page, reports and AI evidence. Facebook combined reactions plus comments exclude shares. Both counters must have identical observation spans. Divide only by combined views from that span with a positive denominator. Aggregate by summing matched counts and views before division. A complete same-time lifetime CSV can supply an otherwise unavailable pair. Separate backfills are not a matched observation. Preserve older organic rates only as technical evidence.

[Meta Insights](https://developers.facebook.com/docs/graph-api/reference/insights/) provides lifetime publication Viewers and 1, 7 and 28-day Page Viewers without a distribution split. Weekly and 28-day counts are stored as distinct point metrics ending on Pacific reporting dates. Never add viewers. The full Page figure is independent of content filters. The three Page collections tested for shares all omitted that field on known positives. Do not retry that investigation.

[Instagram Media Insights](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights) total likes, comments and views include promotions and can include Facebook delivery. Compare matched all-surface counts separately. The new object fields confirmed 3 likes and 1 comment on promoted media 18153897481566287. Shares and saves lack a verified paid-inclusive definition. Optional facebook_views on reels and carousels can report Facebook plays but missing values are not zero. Never infer paid views from residuals.

The 03:01 UTC December 27 scheduled scan had no eligible Facebook publications. Check the next eligible scan or daily run for matched snapshots. Check the first 20 UTC daily run after the legacy Shopify correction for revision handling. Do not trigger a full import for these checks.

The scheduled content worker uses the Page publication ID and lifetime Post Insights. Run `python -m backend.facebook_views --social` inside the configured worker for a catch-up of missing reaction categories. Existing observations remain in place. This mode does not read views.

## Page authorization update · December 26, 2026

The app administrator authorized `pages_read_user_content` for the existing Page. The same production Page token acquired the scope with all prior grants retained. No replacement was needed. The earlier error below predates authorization.

Use `python -m backend.facebook_views --comments` on the Render content worker for missing stream counts. Read only aggregate summaries with limit zero. The stream filter includes replies once. Use the comments edge when the expanded field lacks a count. Permission and rate errors are not zeros. Daily refreshes and due checkpoints use the same collector.

After authorization, standard, photo, multi-image and reel summaries returned explicit zeros. Known positive Page shares still returned only an ID. Reel social actions returned empty dictionaries. Retain separate dated CSV fallback for shares and complete social totals. A partial social result need not fail the scheduled process.

## Sanitized Page API evidence before authorization · December 26, 2026

- The direct reactions and comments summaries, their edges and the combined fields request returned `{"error":{"code":10}}` requiring pages_read_user_content or Page Public Content Access. The stream filter requests replies in the same count. No comments were read.
- A photo with one CSV share returned only `{"id":"<page_post>"}` for fields=shares. The missing shares.count remains unavailable.
- The four-image parent returned `{"name":"post_reactions_by_type_total","period":"lifetime","values":[{"value":{"like":1}}]}`. Count the parent once. Never add photo children.
- On a zero-reaction photo the same metric returned `{"values":[{"value":{}}]}`. The six individual metrics each returned `{"values":[{"value":0}]}`. Only explicit counts support a zero. Likes include care.
- [Page Insights](https://developers.facebook.com/docs/graph-api/reference/insights/) documents no is_from_ads dimension for post reactions. [Post](https://developers.facebook.com/docs/graph-api/reference/post/) shares and [comments](https://developers.facebook.com/docs/graph-api/reference/object/comments/) have no equivalent split.

Combined social totals require all three components from one collection or the explicit Business Suite lifetime total. Never sum the latest independent component readings across timestamps. CSV remains a fallback for lifetime reporting only. Organic and paid engagement and the organic rate remain unavailable.
