"""Only aggregated, pseudonymous report evidence crosses the Groq boundary."""
from backend.meta_performance import LEVELS
from backend.review_ai import structured_review

OBJECTIVES = {
    "Sales": ("orders", "sales", "shop_cpa", "shop_roas", "website_purchases", "website_purchase_value",
              "meta_cpa", "meta_roas", "gross_margin"),
    "Customer acquisition": ("new_customers", "enquiries", "leads", "cpl", "newsletter", "registrations"),
    "Acquisition": ("new_customers", "enquiries", "leads", "cpl", "newsletter", "registrations"),
    "Traffic": ("inline_link_clicks", "link_ctr", "link_cpc", "landing", "visits"),
    "Awareness": ("reach", "impressions", "cpm", "frequency"),
    "Engagement": ("reactions", "comments", "shares", "saves", "engagement", "profile", "engagement_rate", "cpe"),
    "Overall performance": ("impressions", "link_ctr", "link_cpc", "landing", "engagement", "visits",
                            "orders", "sales", "website_purchases", "meta_cpa", "shop_roas"),
}
SECTIONS = ("Executive summary", "Key findings", "Comparative analysis", "Conversion and funnel analysis",
            "Recommended actions", "Data limitations and confidence")
INSTRUCTIONS = """Advise Okoo, a Canadian Citizen watch merchant. Write six concise Markdown sections in the
given order. Address the chosen evaluation objective first, separately from configured objectives.
Messaging conversations are platform actions, separate from verified enquiries and purchases.
Never add or extrapolate reach or frequency across dates, placements, ads or accounts.
Use the provided aliases. Treat inputs as observations only. Quote only supplied numbers, never fill nulls,
derive ratios, add Shopify to Meta, or infer customer journeys. Rates are fractions. Separate observations
from hypotheses. Disclose unclassified spend when present. Never infer a promotion from a title or existing post. Do not rank different objectives, attribution settings, incomplete periods or partial
metrics. Explain comparability limits and missing metrics. Never call small samples winners or failures.
Use low confidence for sparse conversions. Registrations are not newsletter signups or new customers.
Cost per order or purchase is not customer acquisition cost. GA4 sessions cannot prove placement. Distinguish leads, new customers and subscriptions. A current
variant margin estimate takes precedence over the general benchmark and is not verified profit.
Original post lifetime views and paid delivery have different periods and units. Never add them or
treat repeated original observations as distinct. Organic production costs are unknown. No causal claims. Give concrete advisory tests, not automatic changes. Limit to 450 words."""


def evidence(report, level, objective):
    if level not in LEVELS or objective not in OBJECTIVES:
        raise ValueError("Select a valid comparison level and objective.")
    scope = report["scope"]
    keys = list(dict.fromkeys(("spend", *OBJECTIVES[objective], "impressions", "inline_link_clicks",
                               "landing", "messaging", "website_purchases", "orders", "sales")))
    labels = {}

    def item(row, alias):
        result = {"alias": alias}
        for field in ("current", "previous"):
            sample = row[field]
            result[field] = {k: sample[k] for k in ("days", "rows", "complete", "types", "objectives", "settings")}
            result[field]["partial"] = [k for k in keys if k in sample["partial"]]
            result[field]["values"] = {k: sample["values"][k] for k in keys}
            result[field]["reported_rows"] = {k: sample["reported"][k] for k in keys if k in sample["reported"]}
        for field in ("absolute", "percent"):
            result[field] = {k: row[field][k] for k in keys if k in row[field]}
        return result

    records = report["levels"][level]
    if not report["levels"]["Total"][0]["current"]["rows"]:
        raise ValueError("No delivery observations for this selection.")
    if len(records) > 30:
        raise ValueError("Narrow the campaign selection to at most 30 comparison items.")
    comparisons = []
    for i, row in enumerate(records, 1):
        label = row["label"] if level in ("Platforms","Ad types") else f"Item {i}"
        labels[label] = row["label"]
        comparisons.append(item(row, label))
    data = {"scope": {k:v for k,v in scope.items() if k not in ("account_id","campaign_filter","ad_filter","adset_filter")},
            "campaigns_selected": len(scope["campaign_filter"]) or "All", "comparison":level,
            "objective":objective, "priorities":OBJECTIVES[objective], "sections":SECTIONS,
            "total":item(report["levels"]["Total"][0], "Total"), "items":comparisons,
            "sources":"Meta website purchases by conversion date, Shopify last non-direct click with last-visit fallback, GA4 paid sessions",
            "benchmarks_CAD":{"general_margin_per_watch":[60,100], "target_ad_cost_per_sale":[30,40]},
            "source_windows":report["external"], "delivery_disagreements":len(report["issues"]),
            "link_click_exceptions":len(report["flagged"])}
    data["linked_posts"] = [{k:v for k,v in r.items() if not k.endswith("ID")} for r in report.get("linked",[])[:30]]
    return data, labels


def analyze(report, level, objective):
    data, labels = evidence(report, level, objective)
    return {**structured_review(data, INSTRUCTIONS), "labels":labels, "version":report["version"]}
