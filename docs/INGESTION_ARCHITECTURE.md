# How job collection works

Job collection ("ingestion") fetches jobs from outside sources, cleans them and saves them in Supabase Postgres.
It runs on GitHub Actions, not inside the API.

## The steps

| Step | What happens | Where |
|---|---|---|
| 1. Check | Stop early if the database cannot be reached | `check_database()` in `ingestion/processing/storage.py` |
| 2. Fetch | Every source downloads its jobs, all at the same time | `ingestion/<source>/fetcher.py` |
| 3. Filter | Drop jobs that have no posting date, were posted more than 30 days ago, are not tech, or are not in English | `pipeline.py`, `checks.py` and `tech_filter.py` in `ingestion/processing/` |
| 4. Add details | Find skills, work type and experience level in the text | `ingestion/processing/enrich.py` |
| 5. Save | Tidy the location, check every field, add new jobs and update known ones | `save_jobs()` in `ingestion/processing/storage.py` |
| 6. Clean up | Remove jobs posted, or last seen in a source, more than 30 days ago. Saved jobs stay, marked as expired | `cleanup_old_data()` in the database |
| 7. Remove copies | The same job from two sources is kept once | `maintenance/dedupe_jobs.py` |

Jobs that fail the check in step 5 are written to the `ingestion_rejections` table, so we can see why.

## The sources

| Command | Sources | Runs daily? |
|---|---|---|
| `ingest_api.py` | Greenhouse, Lever, Ashby, RemoteOK, Adzuna, Himalayas | Yes, at 6:00 AM IST |
| `ingest_scrapers.py` | Workday, We Work Remotely, Hacker News | No. They will get their own workflow later |

The schedule is in `.github/workflows/ingestion.yml`. GitHub runs schedules only from the `main` branch.

Running either command on a laptop writes to the database in your `.env`.

## Why fetching and cleaning are separate

Fetching mostly waits for other websites, so many downloads can run side by side in threads.
Cleaning is heavy work for the processor, and Python threads cannot share that work. It runs in separate processes instead.

- A fetcher only downloads and returns plain job data. It never looks for skills or checks the language itself.
- It then passes its jobs to `clean_and_save()` in `ingestion/processing/pipeline.py`, which does steps 3 to 5.
- `ingestion/runner.py` runs the sources side by side. It creates one group of processes that all its sources share, so the computer is not overloaded.
- Fewer than 300 jobs are cleaned directly, because starting processes would take longer than the work.

## Adding a new source

1. Create `ingestion/<new_source>/fetcher.py`. Copy `ingestion/greenhouse/fetcher.py` as a starting point.
2. Return a list of jobs with: `source`, `source_job_id`, `title`, `company`, `location`, `raw_description`, `apply_url` and `posted_at`.
3. If the source has a request limit, use `TokenBucket` from `ingestion/processing/rate_limiter.py`, as Adzuna does.
4. Add the source to the `job_sources` table with a new SQL file in `supabase/migrations/`. Without it, no job can be saved.
5. Add its `main` function to the `SOURCES` list in `ingest_api.py`.
6. Give it a place in `SOURCE_PRIORITY` in `maintenance/dedupe_jobs.py`, and a check in `maintenance/canary.py`.
7. Add tests, then compare 20 to 30 saved jobs with the original postings.

To add only a company, edit `data/companies/*.yml`. To add a skill, edit `data/skills.yml`. No code change is needed.

## Known slow parts

- **Adzuna:** 12 countries x 15 searches = 180 requests, at most 24 a minute because of its free plan. That is at least 7 minutes.
- **Himalayas:** at most 1 request a second and 20 jobs a page, so up to about 8 minutes.

## How it got faster (August 2026)

Kept from the old `SPEC.md`. These were measured on the earlier MongoDB version.

| Change | Before | After |
|---|---|---|
| Greenhouse: cleaning moved from threads to processes | 1,269 s for 22,700 jobs | 273 s |
| Language check: skip jobs already checked | about 235 s | 0.07 s |
| Adzuna: searches in parallel (test run) | 50 s | 15 s |
| Himalayas: pages in parallel (test run) | 23 s | 8.8 s |

At that time a full run took about an hour. LinkedIn was the slowest source, estimated at 50 minutes alone, and is no longer collected.
