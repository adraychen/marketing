-- Keep one conversation per organization/platform across both dashboards.
alter table public.marketing_organic_enquiries
    add column traffic_source text check (traffic_source in ('Paid','Organic','Direct','Unknown')),
    add column paid_campaign_id text,
    add column paid_ad_id text,
    add constraint paid_enquiry_source check (
        (traffic_source is distinct from 'Paid' and paid_campaign_id is null and paid_ad_id is null)
        or (traffic_source = 'Paid' and paid_campaign_id is not null and paid_ad_id is not null)
    );
