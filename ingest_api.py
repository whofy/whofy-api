"""Collects jobs from the sources with an API. Runs every day on GitHub Actions:
.github/workflows/ingestion.yml"""
from ingestion.adzuna.fetcher import main as adzuna_main
from ingestion.ashby.fetcher import main as ashby_main
from ingestion.greenhouse.fetcher import main as greenhouse_main
from ingestion.himalayas.fetcher import main as himalayas_main
from ingestion.lever.fetcher import main as lever_main
from ingestion.remoteok.fetcher import main as remoteok_main
from ingestion.runner import run_ingestion

# Name, main function, is it a big source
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
