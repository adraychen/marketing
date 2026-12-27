from backend.connectors.content import facebook_social, REACTION_METRICS
from backend.organic_engagement import supplementary, SOCIAL, annotate, RATE
import pytest


@pytest.mark.parametrize("like,shares,comments,total", [("1",1,0,2),(0,0,0,0),(1,None,0,None),(1,1,None,None)])
def test_social(like,shares,comments,total):
    def read(url,params,key):
        if key=="reaction_categories":
            return {"data":[{"name":k,"period":"lifetime","values":[{"value":like if i==0 else 0}]}
                            for i,k in enumerate(REACTION_METRICS)]}
        if key=="comments":
            assert "filter(stream)" in params["fields"]
            return {"comments":{"summary":{"total_count":comments}}}
        if key=="shares" and shares is not None:
            return {"shares":{"count":shares}}
        return {}
    result=facebook_social(read,"url/42_1",{})
    assert result["reactions"]==int(like)
    assert result.get("social_interactions")==total
    assert result["social_post_id"]=="42_1"


def test_partial_zero_is_missing():
    def read(url,params,key):
        return {"data":[{"name":REACTION_METRICS[0],"period":"lifetime","values":[{"value":0}]}]}
    assert not facebook_social(read,"url/42_1",{})


@pytest.mark.parametrize("count",[0,3,"3"])
def test_stream_fallback_without_comment_details(count):
    states={}
    def read(url,params,key):
        states[key]="No data returned"
        if url.endswith("/comments"):
            assert params=={"filter":"stream","limit":0,"summary":"true"}
            return {"summary":{"total_count":count},"data":[{"message":"ignored"}]}
        assert key in ("comments","shares")
        return {}
    result=facebook_social(read,"url/42_1",states,comments_only=True)
    assert result=={"comments":int(count),"social_post_id":"42_1"}


def test_denied_comments_not_retried_or_zeroed():
    states={}
    def read(url,params,key):
        assert url=="url/42_1"
        states[key]="Permission unavailable"
        return {"shares":{"count":1}} if key=="shares" else {}
    assert facebook_social(read,"url/42_1",states,comments_only=True)=={"shares":1,"social_post_id":"42_1"}


def test_independent_sources():
    t="2026-12-24T12:00:00+00:00"
    row={"Platform":"Facebook","Combined reactions":1,"Combined reactions UTC":t,
         "CSV Reactions (unsplit)":1,"CSV Reactions (unsplit) UTC":t,SOCIAL:2,SOCIAL+" UTC":t}
    row.update(supplementary(row))
    annotate(row)
    assert row["Selected combined reactions source"]=="Graph API"
    assert row["Selected combined social interactions"]==2
    assert row["Selected combined comments"] is None
    assert row[RATE] is None and row["Organic interactions"] is None
