"""Collects jobs from Workday, We Work Remotely and Hacker News. Not part of the
daily run.

They are kept for later, with a schedule of their own. Before that, fix the "Known
weak spot" notes in the three fetchers. To run it by hand (it saves to the
database in `.env`):
    uv run python ingest_scrapers.py

In the public.job_sources table these three are marked as not active.
"""
from ingestion.hackernews.fetcher import main as hackernews_main
from ingestion.scraping.weworkremotely.fetcher import main as wwr_main
from ingestion.scraping.workday.fetcher import main as workday_main
from ingestion.runner import run_ingestion

# Name, main function, is it a big source. Only two big sources run at the same time.
SOURCES = [
    ("Workday", workday_main, True),
    ("We Work Remotely", wwr_main, False),
    ("Hacker News", hackernews_main, False),
]

if __name__ == "__main__":
    run_ingestion("Scrapers", SOURCES)
