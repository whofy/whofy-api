"""Collects jobs from Workday, We Work Remotely and Hacker News. Not part of the
daily run."""
from ingestion.hackernews.fetcher import main as hackernews_main
from ingestion.scraping.weworkremotely.fetcher import main as wwr_main
from ingestion.scraping.workday.fetcher import main as workday_main
from ingestion.runner import run_ingestion

# Name, main function, is it a big source
SOURCES = [
    ("Workday", workday_main, True),
    ("We Work Remotely", wwr_main, False),
    ("Hacker News", hackernews_main, False),
]

if __name__ == "__main__":
    run_ingestion("Scrapers", SOURCES)
