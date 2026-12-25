-- Whofy tables. Order matters: a table must exist before another points to it.
-- job_sources -> users -> jobs -> saved_jobs -> ingestion_rejections


-- 1. Where jobs come from. ---------------------------------------------------
create table public.job_sources (
  id         text primary key,          -- same value the fetchers use, e.g. 'greenhouse'
  name       text not null,
  type       text not null check (type in ('company_board', 'job_api', 'scraper')),
  is_active  boolean not null default true,   -- false = not part of the daily ingestion
  created_at timestamptz not null default now()
);

insert into public.job_sources (id, name, type, is_active) values
  ('greenhouse',     'Greenhouse',       'company_board', true),
  ('lever',          'Lever',            'company_board', true),
  ('ashby',          'Ashby',            'company_board', true),
  ('adzuna',         'Adzuna',           'job_api',       true),
  ('himalayas',      'Himalayas',        'job_api',       true),
  ('remoteok',       'RemoteOK',         'job_api',       true),
  ('workday',        'Workday',          'scraper',       false),
  ('weworkremotely', 'We Work Remotely', 'scraper',       false),
  ('hackernews',     'Hacker News',      'scraper',       false);


-- 2. Whofy users. Passwords and login stay in Supabase's own auth.users. ------
--    Rows here are filled automatically (see the triggers file).
create table public.users (
  id         uuid primary key references auth.users (id) on delete cascade,
  email      text not null unique,
  full_name  text not null,
  provider   text not null default 'email',   -- 'email' or 'google'
  avatar_url text,
  created_at timestamptz not null default now()
);


-- 3. Job listings. -----------------------------------------------------------

-- Builds the word index for a job: title matches count more than skill matches.
-- Postgres only allows "immutable" functions in a generated column, and
-- array_to_string is not marked that way, so it is wrapped here.
create function public.job_search_vector(title text, skills text[])
returns tsvector
language sql immutable parallel safe
set search_path = ''
as $$
  select setweight(to_tsvector('pg_catalog.english', coalesce(title, '')), 'A')
      || setweight(to_tsvector('pg_catalog.english', coalesce(array_to_string(skills, ' '), '')), 'B');
$$;

create table public.jobs (
  id                    uuid primary key default gen_random_uuid(),
  source_id             text not null references public.job_sources (id),
  source_job_id         text not null,
  canonical_fingerprint uuid,             -- md5 of company + title + location; spots the same job on two sources

  title                 text not null check (title <> ''),
  company               text not null check (company <> ''),
  company_domain        text,
  logo_url              text,
  location              text not null check (location <> ''),
  location_tokens       text[] not null default '{}',   -- 'Hyderabad, India' -> {hyderabad,india}
  apply_url             text not null check (apply_url <> ''),
  description           text,             -- job text only; skills are not repeated here
  work_type             text not null check (work_type in ('Remote', 'Hybrid', 'On-site')),
  experience_level      text not null,
  required_skills       text[] not null default '{}',

  posted_at             timestamptz,      -- empty when the source gives no date (Lever)
  added_at              timestamptz not null default now(),
  last_seen_at          timestamptz not null default now(),
  expired_at            timestamptz,      -- set only on old jobs kept because someone saved them

  search_vector         tsvector generated always as
                          (public.job_search_vector(title, required_skills)) stored,

  unique (source_id, source_job_id)       -- a source can't add the same job twice
)
-- Leave 10% of each page free, so the daily last_seen_at update can reuse
-- space on the same page instead of growing the table.
with (fillfactor = 90);


-- 4. Which user saved which job. ----------------------------------------------
create table public.saved_jobs (
  id       uuid primary key default gen_random_uuid(),
  user_id  uuid not null references public.users (id) on delete cascade,  -- delete user -> delete their saves
  job_id   uuid not null references public.jobs (id) on delete restrict,  -- a saved job can't be deleted
  saved_at timestamptz not null default now(),
  unique (user_id, job_id)                -- a user can save a job only once
);


-- 5. Jobs that failed our checks, kept for debugging. --------------------------
create table public.ingestion_rejections (
  id            uuid primary key default gen_random_uuid(),
  source_id     text not null references public.job_sources (id),
  source_job_id text,
  title         text,
  company       text,
  error_type    text not null,
  error_message text not null,
  raw_payload   jsonb not null,           -- the original job, in whatever shape it arrived
  rejected_at   timestamptz not null default now()
);
