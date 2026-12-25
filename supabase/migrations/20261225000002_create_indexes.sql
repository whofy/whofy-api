-- Indexes make lookups fast but take space, so each one must earn its place.
-- Primary keys and unique rules already have their own index.
--
-- last_seen_at has no index on purpose: it changes on every job every day, and
-- indexing it would force Postgres to rewrite index entries for every job.

-- "Newest" sort and the Date posted filter. id breaks ties so pages never repeat a job.
create index jobs_posted_at_idx on public.jobs (posted_at desc nulls last, id);

-- Search box and skill matching.
create index jobs_search_vector_idx on public.jobs using gin (search_vector);

-- Location filter.
create index jobs_location_tokens_idx on public.jobs using gin (location_tokens);

-- Finding the same job on two sources.
create index jobs_canonical_fingerprint_idx on public.jobs (canonical_fingerprint);

-- A user's saved list, newest first.
create index saved_jobs_user_saved_at_idx on public.saved_jobs (user_id, saved_at desc);

-- "Has anyone saved this job?", asked by the daily cleanup.
create index saved_jobs_job_id_idx on public.saved_jobs (job_id);
