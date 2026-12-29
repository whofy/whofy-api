-- Daily cleanup: same as before, plus a lock at the start.
-- Before, a job saved while the cleanup ran could stay without the "expired" mark
-- until the next day.
create or replace function public.cleanup_old_data(retention_days int default 14, keep_rejections int default 500)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  cutoff timestamptz := now() - make_interval(days => retention_days);
  expired int; deleted int; rejections int;
begin
  -- Lock the old jobs first. Someone saving one right now must finish or wait, so
  -- the two steps below agree on which jobs are saved.
  perform 1 from public.jobs j
  where j.last_seen_at < cutoff or j.posted_at < cutoff
  order by j.id
  for update;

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
