-- Exact, non-additive observations. No changes to the delivery facts.
create table if not exists public.marketing_meta_reach (
 organization_id uuid not null references public.marketing_organizations(id) on delete cascade,
 account_id text not null, start_day date not null, end_day date not null,
 ad_ids text[] not null, by_platform boolean not null, observations jsonb,
 fetched_at timestamptz, requested_at timestamptz not null default now(),
 primary key (organization_id,account_id,start_day,end_day,ad_ids,by_platform),
 check (start_day <= end_day)
);
alter table public.marketing_meta_reach enable row level security;
revoke all on public.marketing_meta_reach from public, anon, authenticated;
