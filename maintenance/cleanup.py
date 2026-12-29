"""Removes old jobs by hand.

The daily run already does this at its end (ingestion/runner.py), so this is only
needed when you want it now. It deletes from the database in `.env`:
    uv run python maintenance/cleanup.py

What counts as old is explained in ingestion/processing/retention.py.
"""
import sys
from pathlib import Path
# Lets the script find our other folders when it is started by its file name.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv()

from ingestion.processing.storage import cleanup_old_data, get_collection_stats


def main():
    """Clean up once, then print how many jobs are left for each source."""
    cleaned = cleanup_old_data()
    print(f"Removed {cleaned['deleted']} expired jobs, kept {cleaned['expired']} that someone saved")

    stats = get_collection_stats()
    print(f"Total jobs in DB: {stats['total_jobs']}")
    for source, count in stats["per_source"].items():
        print(f"  {source}: {count}")


if __name__ == "__main__":
    main()
