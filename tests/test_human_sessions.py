from datetime import date, timedelta
from unittest.mock import patch, MagicMock

import pytest

from backend import human_sessions as h

DAY = date(2026, 11, 1)


def test_daily_requires_explicit_zeros_and_matching_human_total():
    groups = [{"human_or_bot_session": kind, "sessions": n} for kind, n in [("human", 5), ("bot", 21)]]
    rows = [{"day": str(DAY + timedelta(days=i)), "sessions": n} for i, n in enumerate([5, 0])]
    end = DAY + timedelta(days=1)
    assert h.verified_days(rows, groups, DAY, end) == {DAY: 5, end: 0}
    for bad in (rows[:1], rows*2, [rows[0], dict(rows[1], sessions=None)], [dict(rows[0], sessions=26), rows[1]]):
        with pytest.raises(h.ContentError):
            h.verified_days(bad, groups, DAY, end)


def test_sync_retries_and_only_updates_verified_pages():
    shop = "example.myshopify.com"
    zone = "America/New_York"
    cur = MagicMock()
    cur.fetchone.return_value = {"timezone": zone}
    cur.fetchall.return_value = []
    cur.rowcount = 1
    def query(client, domain, token, doc, variables):
        q = variables["query"]
        if "GROUP BY" in q:
            row = dict(human_or_bot_session="human", sessions="4")
        elif "WHERE" in q:
            assert "human_or_bot_session = 'human'" in q
            row = dict(day=str(DAY), sessions=4)
        else:
            row = dict(day=str(DAY), sessions=9, sessions_that_completed_checkout=0)
        return dict(shop=dict(myshopifyDomain=shop, ianaTimezone=zone, createdAt=str(DAY)+"T05:00:00Z"),
                    shopifyqlQuery=dict(parseErrors=[], tableData=dict(rows=[row])))
    with patch.object(h, "database") as db, patch.object(h, "datetime", wraps=h.datetime) as dt, patch.object(
            h, "shopify_query", side_effect=query), patch.object(h, "insert_days") as insert, patch.object(
            h, "execute_values") as write:
        dt.now.return_value = h.datetime.fromisoformat("2026-11-02T09:30:00")
        db.return_value.__enter__.return_value = cur
        assert h.sync(None, "org", shop, None) == 1
        assert insert.call_args.args[-1] == {DAY: (9, 0)}
        assert write.call_args.args[-1] == [("org", shop, zone, DAY, DAY, 4)]
        with patch.object(h, "shopify_query", side_effect=h.httpx.ReadTimeout("timeout")) as bad, patch.object(h.time, "sleep"):
            with pytest.raises(h.httpx.ReadTimeout):
                h.sync(None, "org", shop, None)
            assert bad.call_count == 4 and write.call_count == 1

