-- Review and apply in the configured Supabase project if the workflow table is missing.
-- Existing installations: check existing policies/columns and take a backup first.
begin;
create table if not exists public.soilsense_workflows (
  user_id uuid primary key references auth.users(id) on delete cascade,
  phone text,
  payload jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);
alter table public.soilsense_workflows enable row level security;
revoke all on public.soilsense_workflows from anon;
grant select, insert, update on public.soilsense_workflows to authenticated;
grant select on public.soilsense_workflows to service_role;
-- The restrictive policy keeps any pre-existing permissive policy from widening access.
drop policy if exists astra_workflow_guard on public.soilsense_workflows;
create policy astra_workflow_guard on public.soilsense_workflows as restrictive for all to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
drop policy if exists astra_workflow_owner on public.soilsense_workflows;
create policy astra_workflow_owner on public.soilsense_workflows for all to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
commit;
