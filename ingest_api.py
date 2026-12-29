"""Collects jobs from the sources with an API. Runs every day on GitHub Actions:
.github/workflows/ingestion.yml

This is the start of the daily run. What happens in it is in ingestion/runner.py.
To run it by hand (it saves to the database in `.env`):
    uv run python ingest_api.py

The steps for adding a source are in docs/INGESTION_ARCHITECTURE.md. A test checks
that the list below matches the active sources in the public.job_sources table.
"""
from ingestion.adzuna.fetcher import main as adzuna_main
from ingestion.ashby.fetcher import main as ashby_main
from ingestion.greenhouse.fetcher import main as greenhouse_main
from ingestion.himalayas.fetcher import main as himalayas_main
from ingestion.lever.fetcher import main as lever_main
from ingestion.remoteok.fetcher import main as remoteok_main
from ingestion.runner import run_ingestion

# Name, main function, is it a big source. Only two big sources run at the same time.
SOURCES = [
    ("Greenhouse", greenhouse_main, True),
    ("Lever", lever_main, True),
    ("Ashby", ashby_main, True),
    ("RemoteOK", remoteok_main, False),
    ("Adzuna", adzuna_main, False),
    ("Himalayas", himalayas_main, False),
]

if __name__ == "__main__":
    run_ingestion("API", SOURCES)
