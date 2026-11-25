from __future__ import annotations

import logging

from src.computers import config, service

logger = logging.getLogger(__name__)


def run_computers_idle_sweep(payload: dict) -> dict:
    if not config.enabled():
        return {"skipped": "computers_disabled"}
    result = service.sweep_idle()
    for computer_id in result["busy"]:
        try:
            service.touch({"id": computer_id})
        except Exception:
            logger.warning("idle sweep: could not touch busy computer %s", computer_id, exc_info=True)
    logger.info(
        "idle sweep: hibernated=%d terminated=%d busy=%d errors=%d",
        len(result["hibernated"]),
        len(result["terminated"]),
        len(result["busy"]),
        len(result["errors"]),
    )
    return result
