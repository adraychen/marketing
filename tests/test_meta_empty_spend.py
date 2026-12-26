from datetime import date, timedelta
import pytest
from backend import meta_accounts as policy, meta_performance as perf, overview_paid as paid
from frontend.meta_performance import export_rows


@pytest.mark.parametrize("verified,offset,expected", [
    (True, 0, 0.0), (False, 0, None), (None, 0, None), (True, 1, None)
])
def test_no_delivery_requires_every_selected_account(verified, offset, expected):
    day = date(2026, 12, 25)
    last = day - timedelta(days=offset)
    accounts = [dict(account_id=aid, synced_from=day-timedelta(days=10), synced_through=last,
                     synced_at=day, data=dict(currency="CAD"),
                     spend_verified=True if aid == policy.PRIMARY else verified)
                for aid in policy.ACCOUNTS]
    data = dict(accounts=accounts, account=accounts[0],
                daily=[], platform_daily=[], campaigns=[], adsets=[], ads=[])
    report = perf.build(data, ({}, {}, []), perf.Filters(start=day,end=day), day)
    assert report["levels"]["Total"][0]["current"]["values"]["spend"] == expected
    assert list(export_rows(report,"Daily"))[-1]["spend"] == expected
    if expected == 0:
        assert report["levels"]["Daily"][0]["current"]["values"]["spend"] == 0
        assert not report["delivery"]
    group = [dict(platform=paid.META, currency="CAD", zone="America/Toronto",
                  first=a["synced_from"], last=last, spend_verified=a["spend_verified"],
                  rows=[], parts=[]) for a in accounts]
    result = paid.performance(group,[day])
    assert result["spend"] == expected
    assert result["series"][paid.META] == [expected]
