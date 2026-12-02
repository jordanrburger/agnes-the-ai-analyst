from __future__ import annotations

import logging

from src.brain_testing.context import current_test_run

logger = logging.getLogger(__name__)


def holding() -> str | None:
    return current_test_run()


def hold(
    effect: str,
    *,
    name: str | None = None,
    recipient: str | None = None,
    title: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> None:
    run_id = current_test_run()
    logger.info("brain test run %s held %s %s for %s", run_id, effect, name, recipient)
    try:
        from src.repositories import RequiresPostgresBackend, brain_test_held_repo

        try:
            repo = brain_test_held_repo()
        except RequiresPostgresBackend:
            return
        repo.record(
            effect=effect,
            name=name,
            recipient=recipient,
            title=title,
            target_type=target_type,
            target_id=target_id,
        )
    except Exception:
        logger.warning("brain test run %s could not record a held %s", run_id, effect, exc_info=True)
