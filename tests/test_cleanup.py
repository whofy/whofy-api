"""
Tests for the ingest-time age check in ingestion/processing/checks.py.

`is_too_old` must accept both `datetime` and `str` inputs. The database-side
cleanup is covered in test_storage.py.
"""

from datetime import datetime, timezone, timedelta

from ingestion.processing.retention import RETENTION_DAYS
from ingestion.processing.checks import is_too_old


# ─────────────────────────────────────────────────────────────
# is_too_old — accepts str / datetime / None
# ─────────────────────────────────────────────────────────────

def test_is_too_old_string_recent_returns_false():
    """A string ISO timestamp within the age window is NOT too old."""
    recent = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    assert is_too_old(recent) is False


def test_is_too_old_string_ancient_returns_true():
    """A string ISO timestamp older than the window IS too old."""
    ancient = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS + 5)).isoformat()
    assert is_too_old(ancient) is True


def test_is_too_old_datetime_recent_returns_false():
    """Bug 1 regression guard — datetime inputs must be handled, not silently accepted."""
    recent = datetime.now(timezone.utc) - timedelta(days=5)
    assert is_too_old(recent) is False


def test_is_too_old_datetime_ancient_returns_true():
    """
    Bug 1 regression guard — the old code called `.replace("Z", ...)` on datetime
    inputs, hit TypeError, and returned False (i.e., "not too old"), silently
    letting old jobs in. This test locks that behavior down.
    """
    ancient = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS + 5)
    assert is_too_old(ancient) is True


def test_is_too_old_none_returns_false():
    """Missing dates are treated as 'unknown, keep' — not 'old, drop'."""
    assert is_too_old(None) is False
    assert is_too_old("") is False


def test_is_too_old_malformed_string_returns_false():
    """Garbage strings should not crash — degrade to 'keep'."""
    assert is_too_old("not-a-date") is False


def test_is_too_old_naive_datetime_treated_as_utc():
    """A naive datetime (no tzinfo) should be interpreted as UTC, not crash."""
    naive = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=5)
    assert naive.tzinfo is None
    assert is_too_old(naive) is False
