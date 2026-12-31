"""How many days a job stays in Whofy. This is the one place to change it.

A job goes RETENTION_DAYS after it was posted, even when its source still lists it:
many companies forget to take a filled job down. pipeline.py does not keep jobs
without a posting date, because we can't tell when they have to go. Saved
jobs stay, marked as expired.

Used by:
- checks.py, so old jobs are skipped before any slow work is done on them
- the Himalayas, We Work Remotely and Workday fetchers, to leave out old jobs
- storage.py, which passes it to the daily cleanup in the database

Always import it instead of writing the number again. Separate copies once
drifted apart: fetchers took 30 days, the pipeline worked on 28 and storage kept
14, so about half the work of every run was thrown away.

The chatbot's prompt has the number as text, so change it there too.
tests/test_retention.py fails if the prompt or a fetcher no longer agrees.
"""

RETENTION_DAYS = 30
