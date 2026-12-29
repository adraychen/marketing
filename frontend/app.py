import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

# Streamlit adds the entry point's directory to its import path. The app also
# imports packages from the repository root.
project_root = str(Path(__file__).resolve().parents[1])
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from frontend.client import APIError, call, clear_session, store_session
from frontend.marketing_overview import show_marketing_overview
from frontend.reports import show_reports
from frontend import views
from frontend.tiktok_ads import show_tiktok_ads
from frontend.weekly_review import show_weekly_review
from frontend.views import dashboard, campaigns, content, keywords, drafts, select_ad_account, settings

st.set_page_config(page_title="Okoo Marketing", page_icon="📈", layout="wide")
st.markdown("""
<style>
[data-testid="stSidebar"] {border-right: 1px solid rgba(128,128,128,.22);}
[data-testid="stMetricValue"] {font-size: clamp(1.25rem, 2.5vw, 2rem);}
.block-container {max-width: 1440px; padding-top: 2.5rem;}
</style>
""", unsafe_allow_html=True)

NAVIGATION = ("Overview", "Paid Advertising", "Organic Marketing", "Reports & AI Insights")
AD_CONTENT_VIEWS = {"Ads & Assets": content, "Keywords": keywords, "Drafts": drafts}


def sign_in():
    st.title("Okoo Marketing")
    st.caption("Sign in to your organization's marketing workspace.")
    with st.form("sign_in", clear_on_submit=True):
        email = st.text_input("Email", autocomplete="username")
        password = st.text_input("Password", type="password", autocomplete="current-password")
        if st.form_submit_button("Sign in", type="primary"):
            store_session(call("/auth/login", "POST", payload={"email": email, "password": password}))
            st.rerun()


def app():
    # Streamlit can retain old imported modules across a hot deployment.
    fresh_tables = hasattr(views, "begin_table_render")
    if fresh_tables:
        views.begin_table_render()
    health = call("/health", timeout=75)
    mode = health["mode"]
    # A Streamlit hot update can retain imported Python modules from a previous
    # release. Fail closed until this entry point, renderer and API agree.
    from frontend import organic_dashboard
    from importlib import import_module, reload
    exports = import_module("frontend.reporting")
    if not getattr(exports,"DELIVERY_FORMATS",False):
        reload(exports)
    calendar_module = import_module("backend.metrics")
    if not hasattr(calendar_module, "completed_window"):
        reload(calendar_module)
    # Streamlit can evict a submodule while the package retains its previous attribute.
    marketing_overview = import_module("frontend.marketing_overview")
    overview_data = import_module("frontend.overview_data")
    overview = import_module("frontend.overview")
    release = "organic-2026-12-15.1"
    ready = (getattr(organic_dashboard, "RENDERER_VERSION", None) == release
             and health.get("organic_policy") == release)
    overview_release = "overview-2026-12-26.1"

    def renderer_current():
        return (getattr(marketing_overview, "OVERVIEW_VERSION", None) == overview_release
                and hasattr(overview, "visits_csv") and hasattr(overview_data, "visits_csv"))

    api_current = health.get("overview_version") == overview_release
    overview_ready = api_current and renderer_current()
    if mode == "live" and not ready:
        st.warning("Organic reporting is updating. Wait for both services to finish deploying and restart the Streamlit app if this persists.")
    if mode == "live" and ready and not st.session_state.get("token"):
        st.caption("Reporting version · " + release + (" · Overview 4" if overview_ready else " · Overview updating")
                   + (" · Meta 1.1" if fresh_tables and health.get("meta_reporting") == "unified-1" else ""))
    if mode == "live" and not st.session_state.get("token"):
        sign_in()
        return

    orgs = call("/orgs")
    st.sidebar.title("Okoo Marketing")
    st.sidebar.caption("PAID & ORGANIC MARKETING")
    if mode == "live" and st.sidebar.button("Sign out"):
        clear_session()
        st.rerun()
    if mode == "demo":
        st.info("Demo workspace · All advertising data shown here is synthetic.", icon="ℹ️")
    if not orgs:
        st.warning("Your sign-in has no organization membership. Ask your organization admin for access.")
        return

    org_id = st.sidebar.selectbox("Organization", [org["id"] for org in orgs],
                                  format_func=lambda key: next(o["name"] for o in orgs if o["id"] == key))
    org = next(org for org in orgs if org["id"] == org_id)
    base = f"/orgs/{org_id}"
    connections_key = f"connections:{org_id}"
    nav = st.sidebar.radio("Navigation", NAVIGATION, key=f"nav:{org_id}",
                           on_change=st.session_state.update, args=({connections_key: False},))
    flash = st.session_state.pop("flash", None)
    if flash:
        st.success(flash)
    if st.sidebar.checkbox("Connections & Sync", key=connections_key):
        with st.expander("Instagram content and repost imports"):
            from frontend.instagram_report import reposts
            if st.button("Sync Instagram posts and Reels"):
                result = call(base + "/content/sync", method="POST", params={"source": "instagram"}, timeout=3600)
                st.write(result.get("status"))
                if result.get("message"):
                    st.warning(result["message"])
                st.session_state.pop("instagram-account-v4:" + base + "/content", None)
            from datetime import date
            reposts(base + "/content", date.min, date.max)
        settings(mode, org, base)
        return
    if mode == "live" and nav != "Paid Advertising" and not ready:
        return
    st.sidebar.caption("Reporting version · " + release)
    if nav == "Overview":
        if mode == "live" and not overview_ready:
            st.info("Overview is updating. Please try again shortly. The detailed pages are still available.")
            return
        # Long-lived Streamlit sessions may retain either side of the import.
        if "Engagement Rate" not in getattr(overview_data, "ORGANIC_COLUMNS", ()):
            reload(overview_data)
        if "Engagement Rate" not in getattr(overview, "ORGANIC_COLUMNS", ()) or not hasattr(overview, "completed_window"):
            from runpy import run_path
            run_path(str(Path(__file__).with_name("overview.py")))["show"](base,mode)
        else:
            overview.show(base,mode)
        return
    if nav == "Organic Marketing":
        if mode=="live" and not health.get("full_reporting"):
            st.info("Organic reporting is updating. Retry after the API release finishes.")
            return
        from frontend import organic_report
        show = organic_report.show
        if not getattr(organic_report,"MATCHED_PERIOD",False):
            from runpy import run_path
            show = run_path(str(Path(__file__).with_name("organic_report.py")))["show"]
        show(base, org_id=org_id, can_edit=mode == "live" and org.get("role") == "admin")
        return
    if nav == "Paid Advertising":
        st.markdown("""<style>
        [data-testid="stMetricValue"], [data-testid="stMetricValue"] > div,
        [data-testid="stMetricDelta"] > div {
            white-space: normal; overflow: visible; text-overflow: clip;
            overflow-wrap: anywhere;
        }
        [data-testid="stMetricValue"] {font-size: clamp(1.2rem, 2vw, 1.8rem);}
        </style>""", unsafe_allow_html=True)
        platforms = ["All Paid", "Google Ads", "Facebook Ads", "Instagram Ads", "Meta Ads", "ChatGPT Ads", "Reddit Ads"]
        if mode == "live":
            try:
                if call(f"{base}/tiktok-ads/status")["configured"]:
                    platforms.append("TikTok Ads")
            except APIError:
                pass
        platform = st.radio("Paid platform", platforms, horizontal=True, key=f"paid:{org_id}")
        if platform == "All Paid":
            show_marketing_overview(base, mode, paid_only=True)
            return
        if platform in ("Meta Ads", "Facebook Ads", "Instagram Ads") and mode == "live" and (health.get("meta_reporting") != "unified-1" or not health.get("full_reporting")):
            st.info("Meta reporting is updating. Retry after the API release finishes.")
            return
        if platform in ("Meta Ads", "Facebook Ads", "Instagram Ads"):
            # A hot deployment can retain a previous module in an active session.
            renderer = import_module("frontend.meta_performance")
            show_meta_ads = renderer.show
            if not getattr(renderer, "DELIVERY_CUTOFF", False) or not hasattr(renderer,"completed_window"):
                from runpy import run_path
                show_meta_ads = run_path(str(Path(__file__).with_name("meta_performance.py")))["show"]
            placement = None if platform == "Meta Ads" else platform.split()[0].lower()
            show_meta_ads(base, mode, placement)
            return
        if platform == "Reddit Ads":
            from frontend.reddit_ads import show
            show(base)
            return
        if platform == "ChatGPT Ads":
            from frontend.chatgpt_ads import show
            show(base)
            return
        if platform == "TikTok Ads":
            show_tiktok_ads(base)
            return
        nav = st.radio("Google Ads view", ("Dashboard", "Weekly Review", "Campaigns", "Ad Content"),
                       horizontal=True, key=f"google-view:{org_id}")
        if nav == "Ad Content":
            view = st.radio("Ad Content", tuple(AD_CONTENT_VIEWS), horizontal=True, key=f"ad-content:{org_id}")

    if nav == "Reports & AI Insights":
        section = st.radio("Report", ["Report builder", "Content performance", "Instagram account attribution"], horizontal=True, key=f"report:{org_id}")
        if section == "Content performance":
            from frontend.organic_dashboard import show as content_review
            content_review(base, analysis=True)
        elif section == "Instagram account attribution":
            from frontend.instagram_report import account as instagram_account
            last = datetime.now(ZoneInfo("America/Los_Angeles")).date() - timedelta(days=1)
            dates = st.date_input("Instagram dates", (last - timedelta(days=29), last), max_value=last)
            if len(dates) == 2 and (dates[1]-dates[0]).days < 30:
                instagram_account(base + "/content", *dates)
            else:
                st.info("Select up to 30 days.")
        else:
            show_reports(org, base, None, mode)
        return
    account = select_ad_account(org_id, base)
    if account is None:
        st.title(nav)
        st.info("Connect a Google Ads account in Connections & Sync to get started.")
        return

    account_id = account["id"]
    today = datetime.now(ZoneInfo(account["timezone"])).date()
    end = today - timedelta(days=1)
    route = f"{base}/accounts/{account_id}"
    st.caption(f"{account['name']}  ·  {account['currency']}  ·  {account['timezone']}")
    if nav == "Weekly Review":
        show_weekly_review(account, route, end, health.get("review_ai") and org["role"] == "admin")
        return

    selected = st.radio("Date range", ("7 days", "30 days", "90 days", "Custom"), index=1,
                        horizontal=True, key=f"range:{account_id}")
    if selected == "Custom":
        dates = st.date_input("Start and end", (end - timedelta(days=29), end),
                              max_value=today, key=f"dates:{account_id}")
        if len(dates) != 2:
            st.info("Select a start and end date.")
            return
        start, end = dates
    else:
        start = end - timedelta(days=int(selected.split()[0]) - 1)
    report = call(f"{route}/report", params={"start": start.isoformat(), "end": end.isoformat()})
    render = AD_CONTENT_VIEWS[view] if nav == "Ad Content" else campaigns if nav == "Campaigns" else dashboard
    render(report, account, route, start, end)


try:
    app()
except APIError as exc:
    for message in str(exc).splitlines():
        st.error(message)
    if st.session_state.get("token") and st.button("Retry", key="retry-api-error"):
        st.rerun()
