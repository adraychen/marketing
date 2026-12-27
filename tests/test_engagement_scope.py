from backend.organic_engagement import annotate, summarize, RATE, SOCIAL, MEDIA, REACH, TOTAL, csv_fields
from backend.reel_report import qualify


def reading(events, views, end="t"):
    row = {"Platform":"Instagram", TOTAL:events, MEDIA:views, "Interactions through UTC":end,
           "Views through UTC":"t", REACH:4, "CSV reach":795, "Shares":0}
    qualify({"rows":[row]})
    annotate(row)
    return row


def test_reach_separation_and_zero():
    row = reading(0,13)
    assert row["IG reach (scope unknown)"] == 4 and row["CSV reach"] == 795
    assert row[REACH] is None and row[RATE] == 0
    assert row["IG API Shares (scope unknown)"] == 0


def test_weighting_and_coverage():
    rows = [reading(0,78),reading(1,6),reading(None,1),reading(0,0),reading(1,2,"other")]
    result = summarize(rows,"Instagram","Lifetime")
    assert result[RATE] == 1.1905 and result["Rate coverage"] == "2/5"
    assert result["Average interactions per publication"] is None
    assert result["Organic interactions coverage"] == "4/5"
    assert result[REACH] is None


def test_unsplit_clicks_never_added():
    row = {"Platform":"Facebook", MEDIA:10, **csv_fields({"Total clicks":3,"Link Clicks":3,
           "Reactions, Comments and Shares":1,"Reactions":1},{},True)}
    annotate(row)
    result = summarize([row],"Facebook","Lifetime")
    assert result[SOCIAL] == 1 and result["Organic interactions"] is None and result[RATE] is None
