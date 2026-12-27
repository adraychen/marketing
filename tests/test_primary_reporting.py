from unittest.mock import MagicMock, patch

from backend import primary, content_jobs, audience_response as ar
from frontend.meta_performance import labels_for


def test_ig_scope_and_zero():
    raw={"Platform":"Instagram",ar.LIKES:0,ar.COMMENTS:0,ar.IG_COUNT:0,ar.IG_RATE:0,
         ar.IG_VIEWS:23,"Organic media views":5,"Organic reach":7,"Paid views":18,
         "Shares":7,"Saves":8,"Likes / Reactions":80,"Comments":90,
         "Total engagements":22,"Calculated organic rate by views (%)":55,"Engagement rate":1}
    assert primary.row(raw)=={"Platform":"Instagram","All-Surface Views":23,"Organic Views":5,
                              "Likes":0,"Comments":0,"Interactions":0,"Engagement Rate":0}
    assert raw["Shares"]==7


def test_summary_and_detail():
    raw={"Platform":"Facebook","Combined views":10,"Combined comments":2,"Combined reactions":0,
         ar.FB_COUNT:2,ar.FB_RATE:20,"Response denominator":10,ar.VIEWERS:6}
    suite={"Publication views":[{"Platform":"Facebook","Published":2,"Published reels":1}],
           "Audience response":[ar.summary([raw,{"Platform":"Facebook"}],"Facebook")]}
    result=primary.summary(suite)[0]
    assert result["Interactions"]==2 and result["Engagement Rate"]==20
    assert result["Rate coverage"]=="1/2" and result["Published posts"]==1
    assert "Viewers" not in result and primary.row(raw)["Viewers"]==6


def test_meta_account_scope():
    sample={"values":{"reach":None,"frequency":None}}
    report={"scope":{"account_id":"all"},"levels":{"Total":[{"current":sample,"previous":sample}]}}
    assert "reach" not in labels_for(report) and "frequency" not in labels_for(report)
    assert "reach" in labels_for(report,"Accounts") and "spend" in labels_for(report)


def test_optional_shares_do_not_affect_sync():
    metrics=dict(reactions=1,comments=0,post_media_view=10,post_media_view_paid=0,post_media_view_organic=10)
    repo=MagicMock()
    repo.read_items.return_value=[dict(id=1,external_id="p",url="",data={})]
    with patch.object(content_jobs,"database"),patch.object(content_jobs,"repo",repo), \
          patch.object(content_jobs,"facebook_metrics",return_value=metrics):
        content_jobs.post_insights(None,"org","page","fake","v26.0")
        assert repo.sync_status.call_args.args[2]=="succeeded"
        del metrics["comments"]
        content_jobs.post_insights(None,"org","page","fake","v26.0")
        assert repo.sync_status.call_args.args[2]=="partial"
