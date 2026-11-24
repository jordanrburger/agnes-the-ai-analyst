from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

MAX_GUIDANCE_TYPES = 12


def guidance_types() -> list[str]:
    from src.repositories.graph_resolution_pg import ontology_vocabulary

    try:
        return list(ontology_vocabulary().node_types[:MAX_GUIDANCE_TYPES])
    except Exception:
        logger.warning("graph guidance: ontology types unavailable, guidance stays generic", exc_info=True)
        return []


def guidance_types_line() -> str:
    types = guidance_types()
    return f"\nEntity types in this instance: {', '.join(types)}.\n" if types else ""
