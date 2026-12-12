import csv
import io
from datetime import date

import streamlit as st

from frontend.client import APIError, call
from frontend.views import table


def account(route, start, end):
    st.subheader("Account performance")
    st.caption("Account totals may include ads. They cannot be assigned to individual reposts. "
               "Followers and published media reflect the current profile. Choose up to 30 days for insights.")
    key = "instagram-account:" + route
    period = (str(start), str(end))
    refresh = st.button("Refresh account insights", key=key + ":refresh")
    if refresh or st.session_state.get(key, (None,))[0] != period:
        try:
            rows = call(route + "/instagram-account", params=dict(zip(("start", "end"), period)), timeout=55)
        except APIError as exc:
            st.session_state.pop(key, None)
            st.warning(str(exc))
            return
        st.session_state[key] = period, rows
    rows = st.session_state[key][1]
    values = {row["Metric"]: row["Value"] for row in rows}
    for col, label in zip(st.columns(3), ("Views", "Accounts reached", "Followers")):
        value = values.get(label)
        col.metric(label, "—" if value is None else f"{value:,}")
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
    except (ValueError, csv.Error):
        st.error("Use the template headers, YYYY-MM-DD dates and whole counts with evidence. "
                 "Leave unknown values blank and avoid formula prefixes.")
        return
    # Keep integer counts intact when mixed with blank CSV cells.
    table([{k: str(v) if type(v) is int else v for k, v in row.items()} for row in rows],
          download_name=f"instagram-reposts-{start}-{end}.csv")
