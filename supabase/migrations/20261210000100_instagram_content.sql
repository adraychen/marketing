-- Extend the existing tenant-scoped catalog; metrics use the existing snapshot table.
begin;
alter table public.marketing_content_items drop constraint if exists marketing_content_items_source_check;
alter table public.marketing_content_items add constraint marketing_content_items_source_check
    check (source in ('shopify', 'facebook', 'instagram'));
commit;
