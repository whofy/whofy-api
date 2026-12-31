"""Guard tests for the single retention window.

These constants lived in five places and drifted to 30 (fetchers) / 28
(pipeline) / 14 (storage) / 28 (chatbot prompt). The drift was silent and
cost roughly half the nightly enrichment work — fetchers pulled 30 days,
the pipeline enriched everything under 28, and storage deleted everything
over 14.

If a future change re-declares a local cutoff instead of importing
RETENTION_DAYS, one of these fails.
"""
from datetime import datetime, timedelta, timezone

from ingestion.processing.retention import RETENTION_DAYS


def test_age_check_uses_shared_retention_window():
    """The pipeline and save_jobs both use this one check."""
    from ingestion.processing import pipeline, storage
    from ingestion.processing.checks import is_too_old

    just_inside = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS - 1)
    just_outside = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS + 1)

    assert is_too_old(just_inside) is False
    assert is_too_old(just_outside) is True
    assert pipeline.is_too_old is is_too_old
    assert storage.is_too_old is is_too_old


def test_jobs_are_kept_for_30_days():
    assert RETENTION_DAYS == 30


def test_fetchers_do_not_declare_their_own_age_cutoff():
    """
    Himalayas / WWR / Workday each used to carry MAX_AGE_DAYS = 30. Fetching
    a wider window than storage keeps means paying to download, HTML-strip,
    regex, and langdetect jobs that get deleted seconds later.
    """
    from ingestion.himalayas import fetcher as himalayas
    from ingestion.scraping.weworkremotely import fetcher as wwr
    from ingestion.scraping.workday import fetcher as workday

    for mod in (himalayas, wwr, workday):
        assert not hasattr(mod, "MAX_AGE_DAYS"), (
            f"{mod.__name__} re-declares its own age cutoff — import "
            f"RETENTION_DAYS from ingestion.processing.retention instead"
        )
        assert mod.RETENTION_DAYS == RETENTION_DAYS


def test_chatbot_prompt_states_the_real_retention_window():
    """
    The prompt is user-facing product documentation. It claimed 28 days while
    the code deleted at 14.
    """
    from chatbot.chat_service import SYSTEM_PROMPT

    assert f"posted more than {RETENTION_DAYS} days ago are removed" in SYSTEM_PROMPT, (
        "chatbot system prompt no longer states the real retention window"
    )
