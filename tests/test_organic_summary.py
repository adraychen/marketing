from frontend.organic_summary import post_total

PROVENANCE = {"api_version": "v26.0", "observed_at": "2026-12-13T20:00:00Z"}


def test_reported_zero_is_preserved():
    assert post_total([{**PROVENANCE, "metrics": {"post_clicks": 0}}], ("post_clicks",)) == "—"
    assert post_total([{**PROVENANCE, "metrics": {"post_media_view_organic": 0, "breakdown": "is_from_ads"}}], ("post_media_view_organic",)) == "0"


def test_missing_item_metric_does_not_produce_partial_total():
    rows = [{**PROVENANCE, "metrics": {"post_media_view": 11}}, {**PROVENANCE, "metrics": None}]
    assert post_total(rows, ("post_media_view",)) == "—"
    assert post_total([], ("post_media_view",)) == "—"
    rows[0]["metrics"]["post_media_view_organic"] = 7
    assert post_total(rows, ("post_media_view_organic",)) == "—"


def test_unpartitioned_interactions_remain_excluded_even_when_complete():
    rows = [{**PROVENANCE, "metrics": {"reactions": 2, "shares": 1}}]
    assert post_total(rows, ("reactions", "comments", "shares")) == "—"
    rows[0]["metrics"]["comments"] = 0
    assert post_total(rows, ("reactions", "comments", "shares")) == "—"


def test_additive_metrics_across_posts():
    rows = [{**PROVENANCE, "metrics": {"post_media_view": 11}}, {**PROVENANCE, "metrics": {"post_media_view": 4}}]
    assert post_total(rows, ("post_media_view",)) == "—"
    for row, value in zip(rows, (6, 2)):
        row["metrics"].update(post_media_view_organic=value, breakdown="is_from_ads")
    assert post_total(rows, ("post_media_view_organic",)) == "8"
