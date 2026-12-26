begin;
create table public.marketing_suite_batches (
 organization_id uuid not null references public.marketing_organizations(id),
 batch uuid not null default gen_random_uuid(),
 digest text not null, platform text not null, account text not null,
 preset text not null, observed timestamptz not null, zone text not null,
 imported timestamptz not null default now(), reversed timestamptz,
 records jsonb not null, primary key(organization_id,batch), unique(organization_id,digest)
);
create table public.marketing_creative_labels (
 organization_id uuid not null, item_id uuid not null, collection text, creative text,
 primary key(organization_id,item_id),
 foreign key(organization_id,item_id) references public.marketing_content_items(organization_id,id)
);
alter table public.marketing_suite_batches enable row level security;
alter table public.marketing_creative_labels enable row level security;
revoke all on public.marketing_suite_batches, public.marketing_creative_labels from public, anon, authenticated;
commit;
