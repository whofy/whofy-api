"""
Removes a job that is stored twice because it came from two sources.

Same real-world job posted on multiple boards (e.g., an Anthropic role
appearing on both Greenhouse and Ashby) lives as multiple rows in
public.jobs. This script groups by `canonical_fingerprint`, keeps the copies
from the highest-priority source, and deletes the rest.

Runs automatically after every daily ingestion via the GitHub Actions
workflow. That is needed every day: the next ingestion adds the removed copies
again. Also runnable manually. It deletes from the database in `.env`, so add
--dry-run first, to only count:

    uv run python maintenance/dedupe_jobs.py

A copy that somebody saved is never deleted, so it can't vanish from their list.
"""
import sys
from pathlib import Path
# Lets the script find our other folders when it is started by its file name.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv()

from db.postgres import connect


# Higher-quality sources ranked FIRST (lower number = keep this copy).
# Direct-from-ATS sources (the company's own hiring tool, like Greenhouse) beat
# aggregators; aggregators are last because
# their descriptions/apply URLs are re-scraped and often lower-fidelity.
SOURCE_PRIORITY = {
    "greenhouse": 1,
    "ashby":      2,
    "lever":      3,
    "workday":    4,
    "himalayas":  5,
    "hackernews": 6,
    "weworkremotely": 7,
    "remoteok":   8,
    "adzuna":     9,
}

# For a source that is missing above: every known source wins over it.
_UNKNOWN_SOURCE_PRIORITY = 99

# CROSS-SOURCE ONLY. canonical_fingerprint is company + title + location — it
# carries no notion of *which posting* a row is. A large employer routinely has
# several distinct open requisitions with the same title in the same location,
# and on a single board those are separate jobs with separate source_job_ids.
#
# So a group only qualifies when it spans 2+ sources, and only rows from the
# *losing* sources are removed. Rows sharing the winner's source stay: that
# source already told us they're distinct postings by giving them distinct ids.
#
# The query reads in three steps: give every job its source's priority, find the
# best source for each fingerprint, then list the rows of all other sources.
_FIND_DUPLICATES = """
with ranked as (
  select j.id, j.source_id, j.canonical_fingerprint as fp,
         coalesce(p.priority, %(unknown)s) as priority
  from public.jobs j
  left join unnest(%(sources)s::text[], %(priorities)s::int[]) as p (source_id, priority)
    using (source_id)
  where j.canonical_fingerprint is not null and j.expired_at is null
),
winner as (
  select distinct on (fp) fp, source_id
  from ranked
  order by fp, priority, source_id
)
select r.id, r.fp
from ranked r
join winner w using (fp)
where r.source_id <> w.source_id
"""


def dedupe(conn, dry_run: bool = False) -> tuple[int, int]:
    """Keep the highest-priority source's copies of each job, delete the rest.
    Returns (groups, deleted). A group is one real job with copies to remove."""
    duplicates = conn.execute(
        _FIND_DUPLICATES,
        {
            "unknown": _UNKNOWN_SOURCE_PRIORITY,
            "sources": list(SOURCE_PRIORITY),
            "priorities": list(SOURCE_PRIORITY.values()),
        },
    ).fetchall()
    ids = [row[0] for row in duplicates]
    groups = len({row[1] for row in duplicates})

    if dry_run:
        print(f"[dry-run] {groups} cross-source groups; would remove up to {len(ids)} rows. Nothing written.")
        return groups, 0
    if not ids:
        return groups, 0

    print(f"Found {groups} cross-source duplicate groups with {len(ids)} redundant rows...")
    # Lock the jobs first, in a statement of its own. The delete then sees every save
    # made until now. Without it, one save at the wrong moment undid the whole run.
    conn.execute("select id from public.jobs where id = any(%s) order by id for update", (ids,))
    deleted = conn.execute(
        """
        delete from public.jobs j
        where j.id = any(%s)
          and not exists (select 1 from public.saved_jobs s where s.job_id = j.id)
        """,
        (ids,),
    ).rowcount
    return groups, deleted


def main(dry_run: bool = False):
    """Remove the duplicates and print a summary."""
    if dry_run:
        print("DRY RUN — no rows will be deleted.")
    with connect() as conn:
        total_before = conn.execute("select count(*) from public.jobs").fetchone()[0]
        groups, deleted = dedupe(conn, dry_run=dry_run)

    print("\nDedupe summary:")
    print(f"  Duplicate groups: {groups}")
    print(f"  Rows deleted:     {deleted}")
    print(f"  Total before:     {total_before}")
    print(f"  Total after:      {total_before - deleted}")


if __name__ == "__main__":
    # Default stays destructive so the CI workflow is unchanged; pass
    # --dry-run to see what would be removed without writing.
    main(dry_run="--dry-run" in sys.argv)
