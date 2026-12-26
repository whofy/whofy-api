-- Indexes make lookups fast but take space, so each one must earn its place.
-- Primary keys and unique rules already have their own index.
--
-- last_seen_at has no index on purpose: it changes on every job every day, and
-- indexing it would force Postgres to rewrite index entries for every job.

-- "Newest" sort and the Date posted filter. id breaks ties so pages never repeat a job.
create index jobs_posted_at_idx on public.jobs (posted_at desc nulls last, id);

-- Resume matching: jobs that need any of the user's skills.
create index jobs_required_skills_idx on public.jobs using gin (required_skills);

-- Search box.
create index jobs_search_vector_idx on public.jobs using gin (search_vector);

-- Location filter.
create index jobs_location_tokens_idx on public.jobs using gin (location_tokens);

-- "Has anyone saved this job?", asked by the daily cleanup.
-- (A user's own saved list already uses the unique (user_id, job_id) index.)
create index saved_jobs_job_id_idx on public.saved_jobs (job_id);
