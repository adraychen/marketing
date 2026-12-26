-- Server-only reconciliation evidence and retained pre-refresh observations.
create table if not exists public.marketing_meta_spend_audits (
 organization_id uuid not null references public.marketing_organizations(id) on delete cascade,
 account_id text not null, through_day date not null,
 requested_at timestamptz not null default now(), finished_at timestamptz,
 result jsonb, primary key (organization_id,account_id,through_day)
);
create table if not exists public.marketing_meta_spend_history (
 organization_id uuid not null references public.marketing_organizations(id) on delete cascade,
 account_id text not null, saved_at timestamptz not null default clock_timestamp(),
 id bigint generated always as identity primary key,
 observations jsonb not null
);
alter table public.marketing_meta_spend_audits enable row level security;
alter table public.marketing_meta_spend_history enable row level security;
revoke all on public.marketing_meta_spend_audits,public.marketing_meta_spend_history from public,anon,authenticated;
alter table public.marketing_meta_ads_sync_runs drop constraint if exists marketing_meta_ads_sync_runs_status_check;
alter table public.marketing_meta_ads_sync_runs add constraint marketing_meta_ads_sync_runs_status_check
 check(status in ('failed','succeeded','partial','skipped'));
