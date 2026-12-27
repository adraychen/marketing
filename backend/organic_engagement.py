"""Keep unique audiences and unsplit social activity out of organic totals."""
from backend.organic_scope import MEDIA, REACH

TOTAL = "Total engagements"
RATE = "Calculated organic rate by views (%)"
SOCIAL = "CSV reactions + comments + shares (unsplit)"


def csv_fields(values, times, fb):
    fields = ["Comments", "Shares"] + (["Reactions", "Total clicks", "Link Clicks",
                                        "Reactions, Comments and Shares"] if fb else ["Likes", "Saves"])
    result = {"CSV reach UTC": times.get("Reach")}
    for name in fields:
        label = SOCIAL if name == "Reactions, Comments and Shares" else f"CSV {name} (unsplit)"
        result[label] = values.get(name)
        result[label+" UTC"] = times.get(name)
    return result


def annotate(row):
    ig = row["Platform"] == "Instagram"
    count = row.get(TOTAL) if ig else None
    end = row.get("Interactions through UTC")
    matched = (count is not None and end and end == row.get("Views through UTC")
               and row.get("Interactions from UTC") == row.get("Views from UTC")
               and (row.get(MEDIA) or 0) > 0)
    row["Engagement rate"] = count / row[MEDIA] if matched else None
    row[RATE] = 100 * count / row[MEDIA] if matched else None
    row[REACH] = row["Calculated organic rate by reach (%)"] = None
    row["Organic interactions"] = count
    row["Interaction source"] = "IG API total_interactions" if count is not None else None


def summarize(rows, platform, basis):
    selected = [r for r in rows if r["Platform"] == platform]
    n = len(selected)
    out = {"Platform": platform, "Basis": basis, "Eligible": n, REACH: None,
           "Organic reach coverage": f"0/{n}", "Calculated organic rate by reach (%)": None}
    for key, label in [("Organic interactions","Organic interactions"), ("Likes / Reactions","Organic likes or reactions"),
                       ("Comments","Organic comments"), (SOCIAL,SOCIAL)]:
        values = [r[key] for r in selected if r.get(key) is not None
                  and (key == SOCIAL or platform == "Instagram")]
        out[label] = sum(values) if values else None
        out[label+" coverage"] = f"{len(values)}/{n}"
        if key == "Organic interactions":
            out["Average interactions per publication"] = round(sum(values)/n,4) if n and len(values)==n else None
    matched = [r for r in selected if r.get(RATE) is not None]
    views = sum(r[MEDIA] for r in matched)
    events = sum(r["Organic interactions"] for r in matched)
    out.update({RATE: round(100*events/views,4) if views else None, "Matched views":views or None,
                "Matched interactions":events if views else None, "Rate coverage":f"{len(matched)}/{n}",
                "Organic shares":None, "Organic saves":None,
                "Organic source":"Instagram API" if out["Organic interactions"] is not None else None})
    return out


def apply(report, lifetime):
    suite = report["suite"]
    by_id = {(d["Platform"],d["Platform ID"]):d for d in suite["Distribution"]}
    for r in report["rows"]:
        if r["Platform"] not in ("Facebook","Instagram"):
            continue
        annotate(r)
        if lifetime:
            d = by_id.get((r["Platform"],r["Platform ID"]),{})
            r.update({k:v for k,v in d.items() if k.startswith("CSV ") and ("unsplit)" in k or k.startswith("CSV reach"))})
    suite["Engagement summary"] = [
        summarize(report["rows"], p["Platform"], report["scope"]["social_detail"])
        for p in report["platforms"] if p["Platform"] in ("Facebook","Instagram")]
