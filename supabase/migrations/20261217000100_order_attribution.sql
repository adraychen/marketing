create table if not exists public.marketing_order_attribution (
 organization_id uuid not null, shop text not null, order_id text not null,
 report jsonb not null default '{}', journey jsonb not null default '{}',
 collected_at timestamptz not null default now(),
 primary key (organization_id,shop,order_id)
);
alter table public.marketing_order_attribution enable row level security;
revoke all on public.marketing_order_attribution from public, anon, authenticated;
