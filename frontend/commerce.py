from collections import defaultdict

import streamlit as st

from frontend.client import APIError, call
from frontend.views import table


def load_commerce(base, start, end, *, overview=False):
    try:
        params = {"start": str(start), "end": str(end)}
        if overview:
            params["overview"] = True
        return call(f"{base}/commerce", params=params)
    except APIError as exc:
        return {"orders": [], "ga4": [], "coverage": [], "error": str(exc)}


def commerce_totals(data):
    totals = defaultdict(lambda: {"purchases": 0, "revenue": 0, "attributed_purchases": 0, "attributed_revenue": 0})
    for row in data["orders"]:
        for key in totals[row["currency"]]:
            totals[row["currency"]][key] += row[key]
    return dict(totals)


def show_diagnostics(current):
    with st.expander("Commerce sources, coverage, and definitions", expanded=False):
        if current.get("error"):
            st.warning(current["error"])
        totals = commerce_totals(current)
        st.caption(current.get("comparison_note", "Shopify and GA4 are independent measurements."))
        table(current.get("channel_coverage", []))
        table(current.get("channel_comparison", []))
        st.write(current.get("policy", "No commerce import yet."))
        st.write(current.get("attribution_model", "Order-level attribution is not available."))
        st.caption("Dates outside imported coverage remain unavailable. Revenue stays in its original currency. "
                   "GA4 and Shopify counts are separate and may differ.")
        table(current["coverage"])
        table(current.get("latest_runs", []))
        table([{"Currency": code, **values} for code, values in totals.items()])
        table(current["orders"])
        table(current["ga4"])
        st.caption("GA4 channel evidence is an alternative breakdown of sessions, not additional traffic.")
        table(current.get("channel_ga4", []))
