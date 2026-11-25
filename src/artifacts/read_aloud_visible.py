from __future__ import annotations

import logging
from typing import Any

from src.artifacts.read_aloud import limit_blocks, speech_text, table_sentences

logger = logging.getLogger(__name__)


def _row(raw: Any) -> list[tuple[str, bool]]:
    if not isinstance(raw, list):
        return []
    cells = []
    for cell in raw:
        if isinstance(cell, (list, tuple)) and len(cell) == 2:
            cells.append((str(cell[0]), bool(cell[1])))
    return cells


def _blocks(items: list[dict[str, Any]]) -> list[str]:
    blocks: list[str] = []
    for item in items:
        if isinstance(item.get("table"), list):
            blocks.extend(table_sentences([row for row in (_row(r) for r in item["table"]) if row]))
        elif isinstance(item.get("text"), str) and item["text"]:
            blocks.append(item["text"])
    return blocks


def visible_text(artifact_id: str, number: int, html: str) -> tuple[list[str], bool, str]:
    from app.render.visible_text import VisibleTextUnavailable, visible_blocks

    try:
        items, cut = visible_blocks(artifact_id, number)
        blocks, truncated = limit_blocks(_blocks(items))
        truncated = truncated or cut
    except VisibleTextUnavailable as exc:
        logger.info("read-aloud: %s/v%s read from its HTML (render service: %s)", artifact_id, number, exc.code)
    except Exception:
        logger.warning("read-aloud: rendering %s/v%s failed, reading its HTML", artifact_id, number, exc_info=True)
    else:
        if blocks:
            return blocks, truncated, "rendered"
        logger.info("read-aloud: %s/v%s showed no text when rendered, reading its HTML", artifact_id, number)
    blocks, truncated = speech_text(html)
    return blocks, truncated, "static"
