"""Runs several job sources at the same time, then cleans up old jobs.
Started by ingest_api.py and ingest_scrapers.py.

`run_ingestion` is the main function. The first part of the file only makes the
log readable: sources run side by side, so each line starts with the name of
its source, like "[Greenhouse] Stripe: 120 jobs".
"""
import contextvars
import os
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from ingestion.processing.storage import check_database, cleanup_old_data, get_collection_stats

# ── Readable logs ──

# A source starts threads of its own, and Python does not tell those which source
# they belong to. So every task for a thread takes log_prefix (below) along. This
# changes ThreadPoolExecutor for the whole program.
_original_submit = ThreadPoolExecutor.submit


def _patched_submit(self, fn, *args, **kwargs):
    context = contextvars.copy_context()
    return _original_submit(self, context.run, fn, *args, **kwargs)


ThreadPoolExecutor.submit = _patched_submit

# Name of the source a thread works for, printed in front of its log lines.
log_prefix = contextvars.ContextVar('log_prefix', default='')


class ThreadPrefixLogger:
    """Takes the place of the normal output during a run, and puts the source's name
    in front of every line.

    `buffers` holds the unfinished line of each thread until it is complete, so
    lines of different sources never get mixed."""
    def __init__(self):
        self.original_stdout = sys.stdout
        self.buffers = {}
        self.lock = threading.Lock()

    def write(self, text):
        prefix = log_prefix.get()
        if not prefix:
            self.original_stdout.write(text)
            return

        ident = threading.get_ident()
        with self.lock:
            if ident not in self.buffers:
                self.buffers[ident] = ""
                
            self.buffers[ident] += text
            if "\n" in self.buffers[ident]:
                lines = self.buffers[ident].split("\n")
                self.buffers[ident] = lines.pop()
                for line in lines:
                    self.original_stdout.write(f"[{prefix}] {line}\n")
            self.original_stdout.flush()

    def flush(self):
        self.original_stdout.flush()


# ── Running the sources ──

# At most two big sources run at the same time.
heavy_semaphore = threading.Semaphore(2)


def run_source_concurrently(name, fetcher, is_heavy, mp_executor=None):
    """Run one source. Errors are returned, not raised, so one broken source
    never stops the others.

    The fetchers catch most network errors themselves, so a source counts as failed
    when it saves no jobs at all (see clean_and_save in pipeline.py). Known weak spot:
    a source that is only partly broken still counts as "success"."""
    log_prefix.set(name)
    start_time = time.time()
    print(f"Started fetching at {datetime.now(timezone.utc).strftime('%H:%M:%S UTC')}")
    result = {"name": name, "status": "success", "duration": 0.0, "error": None}
    try:
        if is_heavy:
            with heavy_semaphore:
                fetcher(mp_executor=mp_executor)
        else:
            fetcher(mp_executor=mp_executor)
    except Exception as e:
        result["status"] = "failed"
        result["error"] = str(e)
        print(f"ERROR in {name}: {e}")
    finally:
        result["duration"] = time.time() - start_time
        print(f"Completed in {result['duration']:.2f} seconds")
    return result


def run_ingestion(label: str, sources: list[tuple]) -> None:
    """One full run: check the database, run all sources, clean up old jobs, and
    print a summary.

    `sources` is a list of (name, main function, is it a big source). Ends with an
    error code when a source failed, so GitHub Actions shows the run as red.
    """
    start = time.time()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"\n{'='*60}")
    print(f"Whofy Job Ingestion ({label}) — {ts}")
    print(f"{'='*60}\n")

    check_database()

    # From here on everything printed goes through the logger, until `finally`.
    logger = ThreadPrefixLogger()
    sys.stdout = logger

    workers = min(16, max(2, os.cpu_count() or 2))
    results = []
    try:
        # One group of processes for all sources (see process_jobs_batch in
        # pipeline.py), and one thread for each source.
        with ProcessPoolExecutor(max_workers=workers) as shared_mp:
            with ThreadPoolExecutor(max_workers=len(sources)) as executor:
                futures = [
                    executor.submit(run_source_concurrently, name, fetcher, is_heavy, shared_mp)
                    for name, fetcher, is_heavy in sources
                ]
                for future in as_completed(futures):
                    results.append(future.result())
    finally:
        sys.stdout = logger.original_stdout

    print(f"\n--- Source results ---")
    for r in sorted(results, key=lambda x: x["name"]):
        marker = "OK  " if r["status"] == "success" else "FAIL"
        line = f"  [{marker}] {r['name']:15s} ({r['duration']:.1f}s)"
        if r["error"]:
            line += f" — {r['error']}"
        print(line)

    failed = [r for r in results if r["status"] == "failed"]

    if failed:
        print(f"\n{len(failed)} of {len(results)} source(s) FAILED: {', '.join(r['name'] for r in failed)}")

    # Cleanup used to be skipped whenever ANY source failed, on the theory that
    # a source which didn't refresh its jobs' last_seen_at might get them
    # deleted. But deletion requires RETENTION_DAYS of consecutive staleness —
    # a single failed run can't delete anything. Meanwhile skipping cleanup let
    # the collection grow unbounded, which is exactly what cleanup exists to
    # prevent (the free-tier storage budget). One flaky board out of 169 should not
    # switch off retention.
    #
    # We still skip when EVERY source failed: that signals something systemic
    # (no network, no DB) rather than one bad source, and cleanup would likely
    # fail too.
    if failed and len(failed) == len(results):
        print("\nAll sources failed — skipping cleanup (systemic failure, not a flaky source).")
    else:
        print(f"\n--- Cleanup ---")
        cleaned = cleanup_old_data()
        print(f"Expired jobs removed: {cleaned['deleted']}")
        print(f"Expired but saved by someone, kept: {cleaned['expired']}")
        print(f"Old rejections removed: {cleaned['rejections_deleted']}")

    print(f"\n--- Stats ---")
    stats = get_collection_stats()
    print(f"Total jobs in DB: {stats['total_jobs']}")
    for source in sorted(stats["per_source"].keys()):
        print(f"  {source}: {stats['per_source'][source]}")

    elapsed = time.time() - start
    print(f"\nIngestion complete in {elapsed:.1f}s")

    if failed:
        print(f"EXIT: FAILURE — {len(failed)} source(s) failed")
        sys.exit(1)
