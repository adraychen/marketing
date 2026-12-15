import csv
import io
from datetime import date

import streamlit as st

from frontend.client import APIError, call
from frontend.views import table


def account(route, start, end, organic=False):
    if not organic:
        st.subheader("Account performance")
        st.caption("Account totals may include ads. They cannot be assigned to individual reposts. "
               "Followers and published media reflect the current profile. Choose up to 30 days for insights.")
    key = "instagram-account-v3:" + route
    period = (str(start), str(end))
    refresh = not organic and st.button("Refresh account insights", key=key + ":refresh")
    if refresh or st.session_state.get(key, (None,))[0] != period:
        try:
            rows = call(route + "/instagram-account", params=dict(zip(("start", "end"), period)), timeout=55)
        except APIError as exc:
            st.session_state.pop(key, None)
            if organic:
                raise
            st.warning(str(exc))
            return
        st.session_state[key] = period, rows
    rows = st.session_state[key][1]
    if organic:
        from backend.organic_scope import compatible, measurement
        result = {}
        for row in rows:
            key = row.get("Metric")
            if key not in {"Views", "Accounts reached", "Interactions"}:
                continue
            # Only the explicit non-ad account bucket. Never subtract paid reach.
            value = row.get("Organic")
            result[key] = value if key not in result and compatible(row, key) and measurement(value) else None
        return result
    values = {row["Metric"]: row["Value"] for row in rows}
    for col, label in zip(st.columns(3), ("Views", "Accounts reached", "Followers")):
        value = values.get(label)
        col.metric(label, "—" if value is None else f"{value:,}")
    st.markdown("#### Paid and organic attribution")
    st.caption("Paid is the AD category in Instagram Insights. Organic is shown only when explicitly reported. "
               "A blank means no separate figure. Viewers can overlap across media types. "
               "Profile visits, link taps and website clicks have no paid split.")
    columns = ["Metric", "Value", "Paid", "Organic", "Attribution", "Media breakdown"]
    rows = [{**{k: row.get(k) for k in columns}, **row} for row in rows]
    table(rows, download_name=f"instagram-account-{start}-{end}.csv")


FIELDS = ("Repost", "Date", "URL", "Views", "Reach", "Interactions", "Evidence")


def register(data, start, end):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError
    rows = []
    for raw in reader:
        if None in raw or None in raw.values():
            raise ValueError
        row = {k: v.strip() or None for k, v in raw.items()}
        if not row["Repost"] or any(v and v.startswith(("=", "+", "-", "@")) for v in row.values()):
            raise ValueError
        if row["Date"] and not start <= date.fromisoformat(row["Date"]) <= end:
            continue
        for field in ("Views", "Reach", "Interactions"):
            if row[field] is not None:
                if not row["Evidence"] or not row[field].isdecimal():
                    raise ValueError
                row[field] = int(row[field])
        rows.append(row)
    return rows


def reposts(route, start, end):
    st.subheader("Reposts")
    st.caption("Manual register · Import a CSV for this session. Undated items stay visible. "
               "Only enter metrics specific to your repost with a source in Evidence. "
               "Original creators’ counts and account totals are excluded.")
    st.download_button("Download blank register", (",".join(FIELDS) + "\n").encode(),
                       file_name="instagram-reposts.csv", key=route + ":template", on_click="ignore")
    file = st.file_uploader("Import repost register", type="csv", key=route + ":register")
    if file is None:
        st.info("No register loaded. Instagram’s media response did not identify individual reposts.")
        return
    try:
        rows = register(file.getvalue(), start, end)
        st.session_state["reposts:" + route] = file.getvalue()
    except (ValueError, csv.Error):
        st.error("Use the template headers, YYYY-MM-DD dates and whole counts with evidence. "
                 "Leave unknown values blank and avoid formula prefixes.")
        return
    # Keep integer counts intact when mixed with blank CSV cells.
    table([{k: str(v) if type(v) is int else v for k, v in row.items()} for row in rows],
          download_name=f"instagram-reposts-{start}-{end}.csv")

def campaigns(route, start, end, selected=None):
    st.markdown("#### Paid Instagram delivery by campaign and ad")
    st.caption("Instagram placements only, in the ad account time zone. Impressions and ad clicks are separate "
               "from account views and website clicks. Do not add the two reports together.")
    key = "instagram-campaigns:" + route
    period = (str(start), str(end))
    if st.button("Refresh campaign matches", key=key + ":refresh") or st.session_state.get(key, (None,))[0] != period:
        try:
            data = call(route + "/instagram-campaigns", params=dict(zip(("start", "end"), period)), timeout=60)
        except APIError as exc:
            st.warning(str(exc))
            return
        st.session_state[key] = period, data
    data = st.session_state[key][1]
    if selected is not None:
        data = [r for r in data if r["Campaign ID"] in selected]
    if not data:
        st.info("No Instagram placement rows available for these dates.")
        return
    if any(r.get("Coverage") != "Covered" for r in data):
        st.warning("Paid delivery coverage is partial or stale. Totals include imported dates only.")
    st.caption("Each ad appears once per campaign. Source and effective Instagram IDs come from the latest "
               "creative metadata. An exact match links the ad to a synced original. A missing match does "
               "not prove organic delivery. Creative changes may affect historical matches.")
    table(data, download_name=f"instagram-campaigns-{start}-{end}.csv")
