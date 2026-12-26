alter table public.marketing_shopify_sessions_daily
    add column if not exists shopify_human_sessions bigint check (shopify_human_sessions >= 0),
    add column if not exists human_synced_at timestamptz;
