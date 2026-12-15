import csv
import io
from datetime import date
from unittest.mock import MagicMock, patch

import httpx
import pytest

from backend.connectors import instagram
from backend.connectors.content import ContentError
from frontend.organic_data import content_rows, publication_items
from frontend.views import table


def test_discovery_paginates_on_fixed_host_and_classifies_media():
    requests = []
    def respond(request):
        requests.append(request)
        if request.url.params.get("after"):
            return httpx.Response(200, json={"data": [{"id": "2", "timestamp": "2026-12-09T12:00:00Z",
                "permalink": "https://instagram.com/p/2", "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED"}]})
        return httpx.Response(200, json={"data": [{"id": "1", "timestamp": "2026-12-09T12:00:00Z",
            "permalink": "https://instagram.com/reel/1", "media_type": "VIDEO", "media_product_type": "REELS"}],
            "paging": {"next": "https://untrusted.example/?access_token=secret", "cursors": {"after": "next"}}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        rows = list(instagram.media(client, "123", "fake", "v27.0"))
    assert [r["data"]["content_type"] for r in rows] == ["reel", "carousel"]
    assert all(r.url.host == "graph.facebook.com" and "access_token" not in r.url.params for r in requests)


def test_insights_keep_zero_missing_and_metric_failures_separate():
    requested = []
    def respond(request):
        metric = request.url.params["metric"]
        requested.append(metric)
        if metric == "views":
            return httpx.Response(200, json={"data": [{"name": metric, "period": "lifetime", "values": [{"value": 0}]}]})
        if metric == "ig_reels_avg_watch_time":
            return httpx.Response(200, json={"data": [{"name": metric, "period": "lifetime", "total_value": {"value": 1500}}]})
        if metric == "comments":
            return httpx.Response(400, json={"error": {"code": 100, "message": "Invalid metric"}})
        return httpx.Response(200, json={"data": []})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = instagram.insights(client, "123", "fake", "v27.0", "reel")
    assert result["views"] == 0 and result["ig_reels_avg_watch_time"] == 1500
    assert "comments" not in result and "reach" not in result
    assert result["availability"]["comments"] == "Unsupported metric"
    assert set(requested) == set(instagram.METRICS + instagram.REEL_METRICS)


def test_discovery_denial_is_not_an_empty_success():
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"error": {"code": 10}}))) as client:
        with pytest.raises(ContentError, match="Permission unavailable"):
            list(instagram.media(client, "123", "fake", "v27.0"))


def test_publication_filter_toronto_boundaries_and_csv_metrics():
    start, end = date(2026, 12, 8), date(2026, 12, 9)
    base = {"id": "ig", "source": "instagram", "title": "Reel", "url": "https://instagram.com/reel/1"}
    items = [{**base, "published_at": "2026-12-07T20:00:00-05:00"},
             {**base, "id": "after", "published_at": "2026-12-09T23:30:00-05:00"},
             {**base, "id": "unknown", "published_at": None}]
    selected = publication_items(items, start, end)
    assert [r["id"] for r in selected] == ["after"]
    assert publication_items(items, start, end, False) == items
    details = {"after": {"metadata": {"content_type": "reel"}, "lifetime_snapshots": [
        {"api_version": "v26.0", "observed_at": "2026-12-10T04:45:00Z", "metrics": {"source": "Instagram Graph API", "views": 0, "likes": 2, "ig_reels_avg_watch_time": 1500}}]}}
    rows = content_rows(selected, details, start, end, {})
    assert rows[0]["Content type"] == "reel"
    assert rows[0]["Organic media views"] == 0
    assert rows[0]["Reel average watch time (seconds)"] is None
    assert rows[0]["Total engagements"] is None
    with patch("frontend.views.st") as ui:
        table(rows, "instagram.csv")
    exported = ui.download_button.call_args.kwargs["data"].decode("utf-8-sig")
    assert exported == ui.dataframe.call_args.args[0].to_csv(index=False)
    saved = list(csv.DictReader(io.StringIO(exported)))[0]
    assert saved["Comments"] == saved["Organic reach"] == ""
    period = content_rows(selected, details, start, end, {}, "Selected Period Performance")[0]
    assert period["Organic media views"] is None


def test_denied_sync_preserves_existing_observations():
    from backend import instagram_sync as job
    db = MagicMock()
    with patch.object(job, "database", db), patch.object(job.instagram, "media", return_value=[]), \
         patch.object(job.repo, "write_items"), patch.object(job.repo, "read_items", return_value=[
             {"id": "local", "external_id": "123", "data": {"content_type": "reel"}}]), \
         patch.object(job.instagram, "insights", return_value={"availability": {"views": "Authentication failed"}}), \
         patch.object(job.repo, "write_snapshot") as write, patch.object(job.repo, "sync_status") as status:
        assert job.sync(None, "org", "42", "123", "fake", "v27.0") is True
    write.assert_not_called()
    assert status.call_args.args[2] == "failed"
