-- Daily Shopify online-store funnel, read by the service only.
create table if not exists public.marketing_shopify_sessions_daily (
    organization_id uuid not null references public.marketing_organizations(id),
    shop text not null,
    day date not null,
    timezone text not null,
    shop_opened date not null check (day >= shop_opened),
    sessions bigint not null check (sessions >= 0),
    completed bigint not null check (completed between 0 and sessions),
    collected_at timestamptz not null default now(),
    primary key (organization_id, shop, day)
);
alter table public.marketing_shopify_sessions_daily enable row level security;
revoke all on public.marketing_shopify_sessions_daily from public, anon, authenticated;
