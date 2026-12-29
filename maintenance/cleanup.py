import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv()

from ingestion.processing.storage import cleanup_old_data, get_collection_stats


def main():
    cleaned = cleanup_old_data()
    print(f"Removed {cleaned['deleted']} expired jobs, kept {cleaned['expired']} that someone saved")

    stats = get_collection_stats()
    print(f"Total jobs in DB: {stats['total_jobs']}")
    for source, count in stats["per_source"].items():
        print(f"  {source}: {count}")


if __name__ == "__main__":
    main()
