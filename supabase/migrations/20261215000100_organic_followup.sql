begin;
create table public.marketing_organic_links (
    organization_id uuid not null,
    item_id uuid not null,
    content_tag text not null,
    campaign text not null,
    url text not null,
    created_at timestamptz not null default now(),
    primary key (organization_id, content_tag),
    foreign key (organization_id, item_id) references public.marketing_content_items(organization_id, id)
);

create table public.marketing_organic_enquiries (
    organization_id uuid not null references public.marketing_organizations(id),
    id uuid not null default gen_random_uuid(),
    platform text not null check (platform in ('facebook','instagram')),
    conversation text not null,
    enquiry_date date not null,
    item_id uuid,
    model text not null,
    category text not null,
    discount_code text,
    content_tag text,
    status text not null check (status in ('New','Replied','Considering','Purchased','Closed')),
    order_reference text,
    evidence text not null,
    is_test boolean not null default false,
    updated_at timestamptz not null default now(),
    primary key (organization_id,id),
    foreign key (organization_id, item_id) references public.marketing_content_items(organization_id, id),
    foreign key (organization_id, content_tag) references public.marketing_organic_links(organization_id, content_tag),
    unique (organization_id, platform, conversation)
);
create index marketing_enquiries_dates on public.marketing_organic_enquiries (organization_id,enquiry_date);
alter table public.marketing_organic_links enable row level security;
alter table public.marketing_organic_enquiries enable row level security;
-- Admin-only forms use the server connection. No browser database access.
revoke all on public.marketing_organic_links, public.marketing_organic_enquiries from public, anon, authenticated;
commit;
