-- 1. Security. ----------------------------------------------------------------
-- The publishable key is visible to anyone, so nothing is reachable from the
-- browser unless it is allowed here. Whofy's API connects with its own server
-- credentials and is not limited by these rules.

alter table public.job_sources          enable row level security;
alter table public.users                enable row level security;
alter table public.jobs                 enable row level security;
alter table public.saved_jobs           enable row level security;
alter table public.ingestion_rejections enable row level security;

revoke all on public.job_sources, public.users, public.jobs,
              public.saved_jobs, public.ingestion_rejections
  from anon, authenticated;

grant select, insert, update, delete
  on public.job_sources, public.users, public.jobs,
     public.saved_jobs, public.ingestion_rejections
  to service_role;

-- A signed-in user may read their own row and their own saved jobs. Nothing else.
grant select on public.users, public.saved_jobs to authenticated;

create policy "Users read their own profile" on public.users
  for select to authenticated using (id = (select auth.uid()));

create policy "Users read their own saved jobs" on public.saved_jobs
  for select to authenticated using (user_id = (select auth.uid()));


-- 2. Keep public.users in step with Supabase login. ----------------------------
-- Runs when someone signs up, or changes their name or email. Account Settings
-- can keep updating the name the way it does today.
create function public.sync_user()
returns trigger
language plpgsql security definer
set search_path = ''
as $$
begin
  insert into public.users as u (id, email, full_name, provider, avatar_url, created_at)
  values (
    new.id,
    new.email,
    coalesce(
      nullif(trim(new.raw_user_meta_data ->> 'full_name'), ''),
      nullif(trim(new.raw_user_meta_data ->> 'name'), ''),
      split_part(new.email, '@', 1)
    ),
    coalesce(new.raw_app_meta_data ->> 'provider', 'email'),
    coalesce(new.raw_user_meta_data ->> 'avatar_url', new.raw_user_meta_data ->> 'picture'),
    coalesce(new.created_at, now())
  )
  on conflict (id) do update set
    email      = excluded.email,
    full_name  = excluded.full_name,
    provider   = excluded.provider,
    avatar_url = excluded.avatar_url;
  return new;
end;
$$;

revoke execute on function public.sync_user() from public, anon, authenticated;

create trigger sync_user_after_change
  after insert or update of email, raw_user_meta_data, raw_app_meta_data on auth.users
  for each row execute function public.sync_user();

-- Copy accounts that already exist, by making the trigger run once for each.
update auth.users set raw_user_meta_data = raw_user_meta_data;


-- 3. Daily cleanup. --------------------------------------------------------------
-- The ingestion job calls this once a day:  select public.cleanup_old_data();
create function public.cleanup_old_data(retention_days int default 14, keep_rejections int default 500)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  cutoff timestamptz := now() - make_interval(days => retention_days);
  expired int; deleted int; rejections int;
begin
  -- Old but saved by someone: keep it, and mark it expired.
  update public.jobs j set expired_at = now()
  where j.expired_at is null
    and (j.last_seen_at < cutoff or j.posted_at < cutoff)
    and exists (select 1 from public.saved_jobs s where s.job_id = j.id);
  get diagnostics expired = row_count;

  -- Old and not saved: delete it.
  delete from public.jobs j
  where (j.last_seen_at < cutoff or j.posted_at < cutoff)
    and not exists (select 1 from public.saved_jobs s where s.job_id = j.id);
  get diagnostics deleted = row_count;

  -- Keep only the newest rejected jobs, so this table can't grow forever.
  delete from public.ingestion_rejections
  where id not in (
    select id from public.ingestion_rejections
    order by rejected_at desc, id limit keep_rejections
  );
  get diagnostics rejections = row_count;

  return jsonb_build_object('expired', expired, 'deleted', deleted, 'rejections_deleted', rejections);
end;
$$;

revoke execute on function public.cleanup_old_data(int, int) from public, anon, authenticated;
grant execute on function public.cleanup_old_data(int, int) to service_role;
