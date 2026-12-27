# Facebook engagement · v26.0

The scheduled content worker uses the Page publication ID and lifetime Post Insights. Run `python -m backend.facebook_views --social` inside the configured worker for a catch-up of missing reaction categories. Existing observations remain in place. This mode does not read views.

## Sanitized Page API evidence · December 26, 2026

- The direct reactions and comments summaries, their edges and the combined fields request returned `{"error":{"code":10}}` requiring pages_read_user_content or Page Public Content Access. The stream filter requests replies in the same count. No comments were read.
- A photo with one CSV share returned only `{"id":"<page_post>"}` for fields=shares. The missing shares.count remains unavailable.
- The four-image parent returned `{"name":"post_reactions_by_type_total","period":"lifetime","values":[{"value":{"like":1}}]}`. Count the parent once. Never add photo children.
- On a zero-reaction photo the same metric returned `{"values":[{"value":{}}]}`. The six individual metrics each returned `{"values":[{"value":0}]}`. Only explicit counts support a zero. Likes include care.
- [Page Insights](https://developers.facebook.com/docs/graph-api/reference/insights/) documents no is_from_ads dimension for post reactions. [Post](https://developers.facebook.com/docs/graph-api/reference/post/) shares and [comments](https://developers.facebook.com/docs/graph-api/reference/object/comments/) have no equivalent split.

Combined social totals require all three components from one collection or the explicit Business Suite lifetime total. Never sum the latest independent component readings across timestamps. CSV remains a fallback for lifetime reporting only. Organic and paid engagement and the organic rate remain unavailable.
