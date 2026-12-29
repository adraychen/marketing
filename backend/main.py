import os
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from psycopg2.errors import UndefinedTable, UndefinedColumn, UniqueViolation
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend import meta_performance, meta_analysis, meta_accounts
from backend import commerce, content_repository, demo, facebook_analytics, meta_ads, repositories as repo
from backend.auth import Login, Refresh, current_user, session
from backend.config import MODE
from backend.organic_scope import POLICY_VERSION, organic_page, projected_details
from backend.connectors import tiktok
from backend.connectors.meta_ads import MetaAdsError
from backend.connectors.google_ads import GoogleAdsError
from backend import chatgpt_ads
from backend import reddit_ads, organic_followup
from backend.reddit_auth import configuration as reddit_configuration
from backend.connectors.reddit_ads import RedditError
from backend.connectors.chatgpt_ads import AdsError as ChatGPTAdsError, configuration as chatgpt_configuration
from backend.jobs import SyncBusy, configured_org, connector, run_sync
from backend.metrics import previous_period
from backend.models import DraftInput
from backend.review import MIN_CLICKS, weekly_review
from backend.review_ai import FOCUS_PROMPTS, ReviewAIError, enabled as review_ai_enabled, explain
from backend.validation import validate
from backend.evaluation_data import CostModel

app = FastAPI(title="Okoo Marketing Dashboard", version="1.0", debug=False)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, _exc):
    return JSONResponse({"detail": "Check the submitted fields and try again."}, status_code=422)


@app.get("/health")
def health():
    return {"suite_reporting": 2, "mode": MODE, "organic_policy": POLICY_VERSION, "overview_version": "overview-2026-12-26.1",
            "meta_reporting": "unified-1", "reporting_cutoff": "matched-2026-12-29", "full_reporting": 1, "review_ai": MODE == "live" and review_ai_enabled()}


@app.post("/auth/login")
def login(credentials: Login, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return session("password", {"email": credentials.email, "password": credentials.password.get_secret_value()})


@app.post("/auth/refresh")
def refresh(credentials: Refresh, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return session("refresh_token", {"refresh_token": credentials.refresh_token.get_secret_value()})


def orgs(user):
    return [{"id": demo.ORG, "name": "Okoo Demo", "role": "admin"}] if MODE == "demo" else repo.memberships(user)


@app.get("/orgs")
def organizations(user=Depends(current_user)):
    return orgs(user)


def member(org: str, user=Depends(current_user)):
    row = next((row for row in orgs(user) if str(row["id"]) == org), None)
    if row is None:
        raise HTTPException(404, "Organization unavailable.")
    return row


@app.get("/orgs/{org}/overview")
def business_overview(org: str, end: date, start: date | None = None, _member=Depends(member), account_id: str=""):
    if account_id not in meta_accounts.LABELS:
        raise HTTPException(422,"Unknown Meta account.")
    from backend import overview
    today = datetime.now(ZoneInfo("America/Toronto")).date()
    if not date(1900, 1, 1) <= (start or end) <= end < today:
        raise HTTPException(422, "Choose an ordered reporting period.")
    if MODE == "demo":
        return overview.demo_report(start, end)
    return overview.report(org, start, end, account_id)


@app.get("/orgs/{org}/commerce")
def commerce_report(org: str, start: date, end: date, _member=Depends(member), overview: bool = False):
    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose a valid date range of up to 366 days.")
    if MODE == "demo":
        return {"orders": [], "ga4": [], "coverage": [], "policy": commerce.POLICY,
                "attribution_model": commerce.ATTRIBUTION}
    try:
        result = commerce.summary(org, start, end, overview=overview)
    except UndefinedTable:
        raise HTTPException(503, "Apply the commerce metrics migration and run commerce sync.") from None
    return result


@app.get("/orgs/{org}/content")
def content_catalog(org: str, _member=Depends(member)):
    if MODE == "demo":
        return {"campaigns": [], "items": [], "sources": []}
    return content_repository.catalog(org)


@app.get("/orgs/{org}/content/organic-summary")
def organic_summary(org: str, start: date, end: date, _member=Depends(member), overview: bool = False):
    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose a valid date range of up to 366 days.")
    if MODE == "demo":
        return {"rows": []}
    try:
        result = {"rows": content_repository.organic_summary(org, start, end)}
        if overview:
            result["social"] = content_repository.social_coverage(org, start, end)
        return result
    except UndefinedTable:
        raise HTTPException(503, "Organic performance data has not been set up.") from None


@app.get("/orgs/{org}/content/organic-post-summary")
def organic_post_summary(org: str, start: date, end: date, _member=Depends(member)):
    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose a valid date range of up to 366 days.")
    if MODE == "demo":
        return {"rows": []}
    try:
        return {"rows": content_repository.organic_post_summary(org, start, end)}
    except UndefinedTable:
        raise HTTPException(503, "Organic post performance data has not been set up.") from None


@app.get("/orgs/{org}/content/instagram-account")
def instagram_account_report(org: str, start: date, end: date, _member=Depends(member)):
    import re
    from backend.content_jobs import environment
    from backend.connectors.content import ContentError
    from backend.instagram_account import report

    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose an ordered range of up to 366 days.")
    if MODE != "live" or environment("CONTENT_ORGANIZATION_ID") != org:
        raise HTTPException(503, "Instagram account reporting is not configured for this organization.")
    from backend.connectors.instagram import authorized_read
    fallback = environment("CONTENT_INSTAGRAM_ACCESS_TOKEN")
    token = environment("CONTENT_META_PAGE_ACCESS_TOKEN") or fallback
    page = environment("CONTENT_META_PAGE_ID")
    identifier = environment("CONTENT_INSTAGRAM_ACCOUNT_ID")
    version = environment("CONTENT_META_API_VERSION", "v26.0")
    if not token or not (identifier or page).isdecimal() or not re.fullmatch(r"v[0-9]+[.][0-9]+", version):
        raise HTTPException(503, "Check the Instagram account ID and credentials on the API service.")
    try:
        with httpx.Client(timeout=5, follow_redirects=False) as client:
            return authorized_read(token, fallback, lambda credential: report(
                client, page, identifier, credential, version, start, end))
    except ContentError as exc:
        raise HTTPException(502, str(exc)) from None


@app.get("/orgs/{org}/content/facebook-analytics")
def facebook_analytics_report(org: str, start: date, end: date, membership=Depends(member)):
    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose a valid date range of up to 366 days.")
    if MODE == "demo":
        return {"page": [], "availability": [], "pages": [], "manual": [], "can_edit": False}
    try:
        data = facebook_analytics.analytics(org, start, end)
    except UndefinedTable:
        raise HTTPException(503, "Apply the Facebook analytics database migration to enable this section.") from None
    return {**organic_page(data), "can_edit": membership["role"] == "admin"}


def content_editor(membership=Depends(member)):
    if MODE != "live" or membership["role"] != "admin":
        raise HTTPException(403, "An organization admin can manage content records.")
    return membership


organic_followup.register_routes(app, content_editor)


def save_facebook_observation(org, observation, observation_id=None):
    try:
        saved = facebook_analytics.save_manual(org, observation, str(observation_id) if observation_id else None)
    except LookupError:
        raise HTTPException(404, "Facebook Page or content is unavailable in this organization.") from None
    except UniqueViolation:
        raise HTTPException(409, "An observation already exists for this metric and period.") from None
    if saved is None:
        if observation_id:
            raise HTTPException(404, "Manual observation unavailable.")
        raise HTTPException(409, "An observation already exists for this metric and period.")
    return saved


@app.post("/orgs/{org}/content/facebook-analytics/manual")
def create_facebook_observation(org: str, observation: facebook_analytics.ManualObservation,
                                _editor=Depends(content_editor)):
    return save_facebook_observation(org, observation)


@app.put("/orgs/{org}/content/facebook-analytics/manual/{observation_id}")
def edit_facebook_observation(org: str, observation_id: UUID, observation: facebook_analytics.ManualObservation,
                              _editor=Depends(content_editor)):
    return save_facebook_observation(org, observation, observation_id)


@app.delete("/orgs/{org}/content/facebook-analytics/manual/{observation_id}")
def delete_facebook_observation(org: str, observation_id: UUID, _editor=Depends(content_editor)):
    if not facebook_analytics.delete_manual(org, str(observation_id)):
        raise HTTPException(404, "Manual observation unavailable.")
    return {"deleted": True}


@app.get("/orgs/{org}/reddit-ads/status")
def reddit_ads_status(org: str, _member=Depends(member)):
    empty = {"configured": bool(reddit_configuration(org)), "authorized": False, "schema_ready": False, "accounts": [], "runs": []}
    if MODE != "live":
        return {**empty, "configured": False}
    try:
        return reddit_ads.status(org)
    except UndefinedTable:
        return empty


@app.get("/orgs/{org}/reddit-ads/report")
def reddit_ads_report(org: str, start: date, end: date, _member=Depends(member)):
    if start > end or (end-start).days > 730:
        raise HTTPException(422, "Choose a date range of up to 731 days.")
    if MODE != "live":
        return {"accounts": [], "policy": reddit_ads.POLICY, "start": str(start), "end": str(end)}
    try:
        return reddit_ads.report(org, start, end)
    except UndefinedTable:
        raise HTTPException(503, "Apply 20261119000100_reddit_ads.sql before syncing Reddit Ads.") from None


@app.post("/orgs/{org}/reddit-ads/sync")
def reddit_ads_sync(org: str, membership=Depends(member)):
    if MODE != "live" or membership["role"] != "admin":
        raise HTTPException(403, "An organization admin must synchronize Reddit Ads.")
    try:
        return reddit_ads.run_sync(org)
    except reddit_ads.SyncBusy:
        raise HTTPException(409, "A Reddit Ads sync is already running.") from None
    except UndefinedTable:
        raise HTTPException(503, "Apply 20261119000100_reddit_ads.sql before syncing Reddit Ads.") from None
    except RedditError as exc:
        raise HTTPException(502, str(exc)) from None


@app.get("/orgs/{org}/chatgpt-ads/status")
def chatgpt_ads_status(org: str, _member=Depends(member)):
    if MODE != "live":
        return {"configured": False, "schema_ready": False, "accounts": [], "runs": []}
    try:
        return chatgpt_ads.status(org)
    except UndefinedTable:
        return {"configured": bool(chatgpt_configuration(org)), "schema_ready": False, "accounts": [], "runs": []}
    except ChatGPTAdsError as exc:
        raise HTTPException(503, str(exc)) from None


@app.get("/orgs/{org}/chatgpt-ads/report")
def chatgpt_ads_report(org: str, start: date, end: date, _member=Depends(member)):
    if start > end or (end - start).days >= 365:
        raise HTTPException(422, "Choose a date range of up to 365 days.")
    if MODE != "live":
        return chatgpt_ads.empty_report()
    try:
        return chatgpt_ads.report(org, start, end)
    except UndefinedTable:
        raise HTTPException(503, "Apply 20261118000100_chatgpt_ads.sql before syncing ChatGPT Ads.") from None


@app.post("/orgs/{org}/chatgpt-ads/sync")
def chatgpt_ads_sync(org: str, membership=Depends(member)):
    if MODE != "live" or membership["role"] != "admin":
        raise HTTPException(403, "An organization admin must synchronize ChatGPT Ads.")
    try:
        return chatgpt_ads.run_sync(org)
    except chatgpt_ads.SyncBusy:
        raise HTTPException(409, "ChatGPT Ads sync is already running.") from None
    except UndefinedTable:
        raise HTTPException(503, "Apply 20261118000100_chatgpt_ads.sql before syncing ChatGPT Ads.") from None
    except ChatGPTAdsError as exc:
        raise HTTPException(502, str(exc)) from None


@app.get("/orgs/{org}/meta-ads/status")
def meta_ads_status(org: str, _member=Depends(member)):
    if MODE == "demo":
        return {"configured":False,"account_id":None,"accounts":[],"runs":[],"token_expires_at":None,
                "expiry_source":"Unknown", "token_expiring":False, "token_expired":False}
    try:
        return {**meta_ads.status(org), "schema_ready":True}
    except UndefinedTable:
        from backend.connectors.meta_ads import configuration
        config = configuration(org)
        return {"configured":bool(config), "account_id":config["account_id"] if config else None,
                "schema_ready":False,"accounts":[],"runs":[],"token_expires_at":None,
                "expiry_source":"Apply the Meta paid-ads migration", "token_expiring":False, "token_expired":False}
    except MetaAdsError as exc:
        raise HTTPException(503,str(exc)) from None


@app.get("/orgs/{org}/meta-ads/report")
def meta_ads_report(org: str, start: date, end: date, _member=Depends(member), account_id: str=""):
    if account_id not in meta_accounts.LABELS:
        raise HTTPException(422,"Unknown Meta account.")
    if start>end or end-start>timedelta(days=365):
        raise HTTPException(422,"Choose a valid Meta date range of up to 366 days.")
    if MODE == "demo":
        return meta_ads.empty_report()
    try:
        result = meta_ads.report(org,start,end,account_id)
        result.pop("attribution_ads", None)
        return result
    except UndefinedTable:
        raise HTTPException(503,"Apply 20261111000200_meta_paid_ads.sql before importing Meta paid ads.") from None
    except MetaAdsError as exc:
        raise HTTPException(503,str(exc)) from None


@app.get("/orgs/{org}/content/instagram-campaigns")
def instagram_campaigns(org: str, start: date, end: date, membership=Depends(member)):
    from backend.content_jobs import environment
    from backend.instagram_campaigns import delivery

    if MODE != "live" or environment("CONTENT_ORGANIZATION_ID") != org:
        raise HTTPException(503, "Instagram campaign reporting is not configured.")
    ads = meta_ads_report(org, start, end, membership)
    config = meta_ads.configuration(org)
    identifier = environment("CONTENT_INSTAGRAM_ACCOUNT_ID")
    with meta_ads.database() as cur:
        originals = content_repository.read_items(cur, org, "instagram", identifier)
    owned = {r["external_id"]: r["url"] for r in originals}
    with httpx.Client(timeout=6, follow_redirects=False) as client:
        reader = meta_ads.Reader(client, config) if config else None
        return delivery(ads, owned, reader)


@app.post("/orgs/{org}/meta-ads/performance")
def paid_meta_performance(org: str, filters: meta_performance.Filters, membership=Depends(member)):
    if MODE != "live":
        raise HTTPException(404, "Connect a Meta ads account to report delivery.")
    try:
        return meta_performance.report(org, filters)
    except (ValueError, MetaAdsError) as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/orgs/{org}/meta-ads/performance/analysis")
def paid_meta_analysis(org: str, filters: meta_performance.Filters, level: str, objective: str,
                       version: str, membership=Depends(member)):
    if MODE != "live" or membership["role"] != "admin":
        raise HTTPException(403, "An organization admin must request AI analysis.")
    if not review_ai_enabled():
        raise HTTPException(503, "Configure GROQ_API_KEY on the backend for optional AI analysis.")
    report = paid_meta_performance(org, filters, membership)
    if report["version"] != version:
        raise HTTPException(409, "The import changed. Refresh the performance report before analyzing it.")
    try:
        return meta_analysis.analyze(report, level, objective)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except ReviewAIError:
        raise HTTPException(503, "Analysis unavailable. The stored performance figures remain available.") from None


@app.post("/orgs/{org}/meta-ads/sync")
def meta_ads_sync(org: str, membership=Depends(member)):
    if MODE != "live" or membership["role"] != "admin":
        raise HTTPException(403,"An organization admin must synchronize Meta paid ads.")
    try:
        days = int(os.getenv("META_ADS_LOOKBACK_DAYS","90"))
        counts = meta_ads.run_sync(org,days)
        return {"counts":counts, "status":"Partial" if counts["partial"] else "Completed"}
    except meta_ads.SyncBusy:
        raise HTTPException(409,"A Meta paid-ads sync is already running.") from None
    except UndefinedTable:
        raise HTTPException(503,"Apply 20261111000200_meta_paid_ads.sql before importing Meta paid ads.") from None
    except (MetaAdsError,ValueError) as exc:
        raise HTTPException(502,str(exc) if isinstance(exc,MetaAdsError) else "Check META_ADS_LOOKBACK_DAYS (1-365).") from None


@app.get('/orgs/{org}/meta-ads/evaluation')
def campaign_evaluation(org: str, start: date, end: date, _member=Depends(member)):
    from backend import campaign_evaluation as evaluation, evaluation_data
    if start > end or end-start > timedelta(days=365):
        raise HTTPException(422, 'Choose a valid period of up to 366 days.')
    if MODE == 'demo':
        return {'start': str(start), 'end': str(end), 'policy': evaluation.NOTE, 'campaigns': [],
                'source_snapshots': [], 'unallocated_ga4_traffic': [], 'unallocated_shopify_orders': 0}
    try:
        current = meta_ads.report(org, start, end)
        prior_start, prior_end = previous_period(start, end)
        previous = meta_ads.report(org, prior_start, prior_end)
        try:
            outcomes = commerce.summary(org, start, end)
        except UndefinedTable:
            outcomes = {'coverage': [], 'orders': [], 'ga4': [], 'latest_runs': []}
        return evaluation.evaluate(current, previous, outcomes, evaluation_data.evidence(org, start, end),
                                   meta_ads.status(org), start, end,
                                   os.getenv('CONTENT_STOREFRONT_URL', 'https://okoostore.com'))
    except UndefinedTable:
        raise HTTPException(503, 'Meta paid reporting schema is unavailable.') from None
    except MetaAdsError as exc:
        raise HTTPException(503, str(exc)) from None


@app.put('/orgs/{org}/meta-ads/campaigns/{campaign_id}/cost-model')
def campaign_cost_model(org: str, campaign_id: str, model: CostModel, membership=Depends(member)):
    from backend import evaluation_data
    if MODE != 'live' or membership['role'] != 'admin':
        raise HTTPException(403, 'An organization admin must save cost assumptions.')
    from backend.connectors.meta_ads import configuration
    config = configuration(org)
    if not config:
        raise HTTPException(404, 'Configured Meta account unavailable.')
    try:
        with repo.database() as cur:
            cur.execute("""select 1 from marketing_meta_ads_resources where organization_id=%s
                and account_id=%s and kind='campaigns' and resource_id=%s""", (org,config['account_id'],campaign_id))
            if not cur.fetchone():
                raise HTTPException(404, 'Campaign unavailable.')
        evaluation_data.save_cost_model(org,config['account_id'],campaign_id,model)
    except UndefinedTable:
        raise HTTPException(503, 'Apply the campaign evaluation migration before saving costs.') from None
    return {'saved': True}


@app.post('/orgs/{org}/meta-ads/campaigns/{campaign_id}/analysis')
def campaign_analysis(org: str, campaign_id: str, start: date, end: date, membership=Depends(member)):
    from backend.review_ai import explain_campaign
    if MODE != 'live' or membership['role'] != 'admin':
        raise HTTPException(403, 'An organization admin must request AI analysis.')
    if not review_ai_enabled():
        raise HTTPException(503, 'Configure GROQ_API_KEY on the backend for optional AI analysis.')
    evidence = campaign_evaluation(org, start, end, membership)
    campaign = next((c for c in evidence['campaigns'] if c['campaign_id'] == campaign_id), None)
    if campaign is None:
        raise HTTPException(404, 'Campaign unavailable.')
    try:
        return explain_campaign(campaign)
    except ReviewAIError as exc:
        raise HTTPException(503, str(exc)) from None


@app.get("/orgs/{org}/tiktok-ads/status")
def tiktok_status(org: str, _member=Depends(member)):
    configured = MODE == "live" and tiktok.configured(org)
    return {"configured": configured, "advertiser_id": tiktok.advertiser_for(org) if configured else None}


@app.get("/orgs/{org}/tiktok-ads/report")
def tiktok_report(org: str, start: date, end: date, _member=Depends(member)):
    if not tiktok_status(org, _member)["configured"]:
        raise HTTPException(404, "TikTok Ads is not connected for this organization.")
    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose a valid TikTok date range of up to 366 days.")
    try:
        with httpx.Client(timeout=15) as client:
            rows = tiktok.campaign_report(
                client, tiktok.advertiser_for(org), os.environ["TIKTOK_ADS_ACCESS_TOKEN"].strip(), start, end,
            )
    except tiktok.TikTokReportError as exc:
        raise HTTPException(502, str(exc)) from None
    except (httpx.HTTPError, KeyError, TypeError, ValueError, OverflowError):
        raise HTTPException(502, "TikTok reporting is temporarily unavailable.") from None
    return {"rows": rows}


@app.get("/orgs/{org}/content/items/{item_id}")
def content_details(org: str, item_id: UUID, start: date, end: date, _member=Depends(member)):
    if start > end or end - start > timedelta(days=365):
        raise HTTPException(422, "Choose a valid content date range of up to 366 days.")
    item = None if MODE == "demo" else content_repository.details(org, str(item_id), start, end)
    if item is None:
        raise HTTPException(404, "Content item unavailable.")
    return projected_details(item, end)


@app.get("/orgs/{org}/content/campaigns/{slug}/links")
def content_campaign_links(org: str, slug: str, _member=Depends(member)):
    if MODE == "demo":
        return {"products": [], "ads": []}
    return content_repository.linked_entities(org, slug)


def integration(org: str, membership=Depends(member)):
    if MODE != "live" or org != configured_org():
        raise HTTPException(409, "Google Ads integration is unavailable for this organization.")
    if membership["role"] != "admin":
        raise HTTPException(403, "An organization admin must manage Google Ads connections.")
    return membership


def account_list(org):
    return demo.accounts() if MODE == "demo" else repo.accounts(org)


@app.get("/orgs/{org}/accounts")
def accounts(org: str, _membership=Depends(member)):
    return account_list(org)


def selected_account(org: str, account_id: str, _membership=Depends(member)):
    row = next((row for row in account_list(org) if str(row["id"]) == account_id), None)
    if row is None:
        raise HTTPException(404, "Advertising account unavailable.")
    return row


@app.get("/orgs/{org}/discovery")
def discover(org: str, _admin=Depends(integration)):
    try:
        with httpx.Client(timeout=30) as client:
            return connector(client).discover()
    except GoogleAdsError as exc:
        raise HTTPException(502, str(exc)) from None


@app.post("/orgs/{org}/accounts")
def connect(org: str, resource: str, admin=Depends(integration)):
    account = next((account for account in discover(org, admin) if account.resource == resource), None)
    if account is None:
        raise HTTPException(404, "Google Ads account unavailable to this connection.")
    return {"id": repo.connect_account(org, account)}


@app.get("/orgs/{org}/accounts/{account_id}/report")
def report(org: str, account_id: str, start: date, end: date, account=Depends(selected_account)):
    if start > end or end - start > timedelta(days=365) or start < date(2000, 1, 1):
        raise HTTPException(422, "Choose a valid report range of up to 366 days.")
    previous_start, _ = previous_period(start, end)
    if MODE == "demo":
        return demo.snapshot(account_id, previous_start, end)
    return repo.snapshot(org, account_id, previous_start, end, account["currency"])


@app.post("/orgs/{org}/accounts/{account_id}/weekly-review/ai")
def weekly_review_ai(org: str, account_id: str, end: date,
                     account=Depends(selected_account), membership=Depends(member), focus: str = "performance"):
    if MODE != "live" or not review_ai_enabled():
        raise HTTPException(409, "AI summaries are unavailable on this backend.")
    if membership["role"] != "admin":
        raise HTTPException(403, "An organization admin must request the AI summary.")
    if focus not in FOCUS_PROMPTS:
        raise HTTPException(422, "Choose a supported AI review focus.")
    today = datetime.now(ZoneInfo(account["timezone"])).date()
    if not date(2000, 1, 14) <= end < today:
        raise HTTPException(422, "Choose a completed week for this account.")
    start = end - timedelta(days=6)
    snapshot = repo.snapshot(org, account_id, end - timedelta(days=13), end, account["currency"])
    review = weekly_review(snapshot, account, start, end)
    if not review["has_activity"]:
        raise HTTPException(409, "The review needs two imported weeks and campaign activity.")
    if not review["ai_ready"]:
        raise HTTPException(409, f"The AI summary needs at least {MIN_CLICKS} clicks in each week.")
    try:
        return explain(review, account["currency"], focus)
    except ReviewAIError as exc:
        raise HTTPException(502, str(exc)) from None


@app.get("/orgs/{org}/accounts/{account_id}/drafts")
def drafts(org: str, account_id: str, _account=Depends(selected_account)):
    return demo.drafts(account_id) if MODE == "demo" else repo.drafts(org, account_id)


@app.put("/orgs/{org}/accounts/{account_id}/drafts")
def save_draft(org: str, account_id: str, resource: str, draft: DraftInput,
               user=Depends(current_user), _account=Depends(selected_account)):
    issues = validate(draft.creative)
    if issues:
        raise HTTPException(422, issues)
    creative = draft.creative.model_dump()
    try:
        if MODE == "demo":
            version = demo.save_draft(account_id, resource, creative, draft.version)
        else:
            version = repo.save_draft(org, account_id, resource, user, creative, draft.version)
    except LookupError:
        raise HTTPException(404, "Responsive search ad unavailable.") from None
    except ValueError:
        raise HTTPException(409, "The draft changed. Reload the editor and try again.") from None
    return {"version": version}


@app.delete("/orgs/{org}/accounts/{account_id}/drafts", status_code=204)
def discard_draft(org: str, account_id: str, resource: str, version: int = Query(ge=1),
                  _account=Depends(selected_account)):
    if MODE == "demo":
        deleted = demo.discard_draft(account_id, resource, version)
    else:
        deleted = repo.discard_draft(org, account_id, resource, version)
    if not deleted:
        raise HTTPException(409, "The draft changed. Reload the editor and try again.")


@app.get("/orgs/{org}/accounts/{account_id}/sync")
def history(org: str, account_id: str, _account=Depends(selected_account)):
    return [] if MODE == "demo" else repo.sync_history(org, account_id)


@app.post("/orgs/{org}/accounts/{account_id}/sync")
def synchronize(org: str, _admin=Depends(integration), account=Depends(selected_account)):
    try:
        return run_sync(org, account)
    except SyncBusy:
        raise HTTPException(409, "A sync is already running for this account.") from None
    except GoogleAdsError as exc:
        raise HTTPException(502, str(exc)) from None


@app.post("/orgs/{org}/content/sync")
def sync_content_selected(org: str, source: str, membership=Depends(member)):
    from backend.content_jobs import environment, main as run_content
    if MODE != "live" or membership["role"] != "admin":
        raise HTTPException(403, "An organization admin must synchronize content.")
    if source not in {"facebook", "shopify", "instagram"}:
        raise HTTPException(422, "Choose Facebook, Instagram or Shopify.")
    configured_org = environment("CONTENT_ORGANIZATION_ID")
    if not configured_org:
        raise HTTPException(503, "Set CONTENT_ORGANIZATION_ID on the API service to this organization's ID, "
                            "and copy the content sync credentials and feature flags from the scheduled worker. "
                            "Restart the API service, then retry.")
    if configured_org != org:
        raise HTTPException(403, "CONTENT_ORGANIZATION_ID on the API service does not match this organization. "
                            "Check the selected organization and the API service configuration, then restart the service.")
    try:
        with content_repository.collect_sync_results() as results:
            failed = run_content([], platforms={source})
    except SystemExit:
        raise HTTPException(503, "Check content sync configuration on the API service.") from None
    except (UndefinedTable, UndefinedColumn):
        raise HTTPException(503, "Apply the content reporting migrations before syncing.") from None
    if failed == 2:
        return {"status": "skipped", "message": "A content sync is already running."}
    # An unconfigured API service can legitimately skip every collector even
    # though the CLI exits successfully. Never report this as a completed import.
    relevant = {"facebook": ("facebook", "facebook_insights", "facebook_page_insights"),
                "instagram": ("instagram", "instagram_insights"),
                "shopify": ("shopify", "ga4_channels", "shopify_orders", "ga4_store")}[source]
    runs = {name: results.get(name, {"status": "skipped", "message": "No run recorded."}) for name in relevant}
    problems = [f"{name} {run['status']}. {run.get('message') or 'Check source status.'}"
                for name, run in runs.items() if run["status"] != "succeeded"]
    status = "partial" if failed or problems else "completed"
    if all(run["status"] == "skipped" for run in runs.values()):
        status = "skipped"
    elif any(run["status"] == "failed" for run in runs.values()) and not any(
            run["status"] in {"succeeded", "partial"} for run in runs.values()):
        status = "failed"
    if any(run["status"] == "skipped" for run in runs.values()):
        problems.append("Check the API service configuration against the scheduled content worker.")
    return {"status": status, "message": " ".join(problems) or None, "collectors": runs}

from backend import reporting


@app.post("/orgs/{org}/content/performance")
def organic_performance(org: str, filters: reporting.Organic, membership=Depends(member)):
    if MODE=="demo":
        return reporting.project(filters,{"items":[],"sources":[]},{},{"page":[]},{},{})
    try:
        return reporting.organic(org,filters)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None


@app.post("/orgs/{org}/content/performance/analysis")
def organic_analysis(org: str, filters: reporting.Organic, level: str, objective: str, version: str,
                     membership=Depends(member)):
    if MODE!="live" or membership["role"]!="admin":
        raise HTTPException(403,"Organization admin required.")
    if not review_ai_enabled():
        raise HTTPException(503,"Configure GROQ_API_KEY on the backend for optional AI analysis.")
    report=organic_performance(org,filters,membership)
    if report["version"]!=version:
        raise HTTPException(409,"Source data changed. Refresh the report first.")
    try:
        evidence,labels=reporting.evidence(report,level,objective)
        # Render dates and differently sampled historical totals outside the model.
        header = [f"**Selected period** · {filters.start.isoformat()} – {filters.end.isoformat()}"]
        for key in ("start", "end", "previous_start", "previous_end", "cutoff"):
            evidence["scope"].pop(key, None)
        for item in evidence["items"]:
            rows = item.get("observed_subtotals", [])
            for row in rows:
                if row["Basis"] == "Previous observed":
                    for metric in ("Combined Views", "Organic Views","All-Surface Views"):
                        if row.get(metric) is not None:
                            header.append(f"{item['platform']} · Previous sample · {metric} · "
                                          f"{row[metric]} ({row[metric+' coverage']} posts). "
                                          "Observation spans and samples can differ. No trend inferred.")
            if rows:
                item["observed_subtotals"] = [r for r in rows if r["Basis"] != "Previous observed"]
        instructions = meta_analysis.INSTRUCTIONS + (
            " The dashboard supplies dates and historical sample totals separately. Omit calendar dates."
            " Never infer trends from differently sampled totals or compare combined views with organic views."
            " IG Media Insights views are organic. IG total_views includes ad and Facebook delivery. Watch scope is unknown. Never infer organic from followers or ad status."
            " Keep CSV and API separate. Do not compute ratios with partial or mismatched samples."
            " For Reels compare similar ages and durations, cite sample sizes and numerical evidence."
            " Distinguish hypotheses from observations. No winners from small samples or unequal spend."
            " Recommend the next product, opening, format, duration and CTA experiment where supported."
            " Watched percentage is not completion or retention. Never infer seconds from interval indices."
            " Audience response rates exclude shares and saves. Instagram all-surface metrics may overlap Facebook. Never present them as Instagram-only or compare them directly to Facebook. Never sum viewers."
            " Interactions are combined reactions or likes plus comments. Engagement Rate is percentage points from matched interactions divided by compatible total views. Never use organic-only engagement."
            " Compare boosted and unboosted work separately. Unknown promotion status is not unboosted. Explain scope differences, incomplete coverage and missing values. Never replace missing measurements with zero."
            " Always call unsplit Facebook views combined (paid and organic). Never present these as organic-only,"
            " even in headlines. Do not combine them with Instagram views. Observation spans are not full days."
        )
        if level=="Reels":
            from backend.reel_report import evidence_table
            header.append(evidence_table(report["suite"]["Reel performance"]))
            instructions += (
                " The dashboard renders the complete numeric table. Write interpretation in prose only."
                " Do not generate another table or footnotes. Respect labeled Instagram scope. Facebook combined views and CSV organic"
                " views are separate evidence. Never infer paid delivery from a combined field."
                " Cite the native Instagram skip percentages where supplied. Lower skip suggests a possible"
                " opening improvement to test. Do not treat it as a completion rate."
            )
        review = meta_analysis.structured_review(evidence,instructions)
        if any(item["platform"] == "Facebook" for item in evidence["items"]):
            review["summary"] = ("**Facebook scope** · Combined views include any paid delivery. "
                                 "Only an explicit non-ad breakdown verifies organic views.\n\n" + review["summary"])
        review["summary"] = "\n\n".join(header + [review["summary"]])
        return {**review,"version":version,"labels":labels}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    except ReviewAIError:
        raise HTTPException(503,"Analysis unavailable. Stored performance remains available.") from None

@app.post("/orgs/{org}/content/suite/{action}")
def suite_action(org: str, action: str, payload: dict, membership=Depends(member)):
    import csv
    from backend import suite
    if MODE!="live" or membership["role"]!="admin":
        raise HTTPException(403,"Organization admin required.")
    try:
        return suite.manage(org,action,payload)
    except (ValueError,KeyError,AttributeError,TypeError,csv.Error,OverflowError):
        raise HTTPException(422,"Check the account, lifetime export, numeric fields, IDs and timestamps.") from None
