from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

CRAFT_PATH = Path(__file__).with_name("craft.md")


def craft_text() -> str:
    try:
        from app.instance_config import with_brand

        return with_brand(CRAFT_PATH.read_text(encoding="utf-8").strip())
    except Exception:
        logger.warning("agent craft text unavailable", exc_info=True)
        return ""
