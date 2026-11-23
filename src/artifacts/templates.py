from __future__ import annotations

import logging
from typing import Any

from src.artifacts.search_models import (
    TEMPLATE_MIN_ARTIFACTS_MAX,
    EmbeddingsConfig,
    nearby_template_min_artifacts,
    nearby_template_similarity,
)

log = logging.getLogger(__name__)

BATCH_ARTIFACTS = 50
WRITE_BATCH = 5000
STATEMENT_TIMEOUT_MS = 60000
LISTED_CAP = TEMPLATE_MIN_ARTIFACTS_MAX

FLAGGED = "flagged"
CLEAR = "clear"
MORE = "more"


def first_listed(minimum: int) -> int:
    return min(LISTED_CAP, max(4 * int(minimum), int(minimum) + 10))


def decide(within: int, artifacts: int, listed: int, minimum: int) -> str:
    if artifacts >= minimum:
        return FLAGGED
    if within >= listed and listed < LISTED_CAP:
        return MORE
    return CLEAR


def _sections() -> Any:
    from src.repositories import artifact_search_sections_repo

    return artifact_search_sections_repo()


def detect(config: EmbeddingsConfig) -> dict[str, Any]:
    sections = _sections()
    minimum = nearby_template_min_artifacts()
    with sections.template_lock() as held:
        if not held:
            return {"status": "skipped"}
        if sections.vector_enabled():
            return _in_database(sections, config, minimum)
        return _in_memory(sections, config, minimum)


def _write(sections: Any, keys: list[tuple[str, str, int, int]], flags: list[bool], tally: list[int]) -> None:
    for start in range(0, len(keys), WRITE_BATCH):
        part = keys[start : start + WRITE_BATCH]
        tally[0] += sections.set_templates(
            [k[0] for k in part],
            [k[1] for k in part],
            [k[2] for k in part],
            [k[3] for k in part],
            flags[start : start + WRITE_BATCH],
            timeout_ms=STATEMENT_TIMEOUT_MS,
        )


def _in_database(sections: Any, config: EmbeddingsConfig, minimum: int) -> dict[str, Any]:
    if not sections.vector_index_ready(config.dimensions):
        log.info("artifacts: template detection waits for the section vector index")
        return {"status": "waiting"}
    ids = sections.template_artifact_ids(config.fingerprint)
    capped = errors = 0
    tally = [0]
    counting = {
        "fingerprint": config.fingerprint,
        "dimensions": config.dimensions,
        "similarity": nearby_template_similarity(),
        "timeout_ms": STATEMENT_TIMEOUT_MS,
    }
    for start in range(0, len(ids), BATCH_ARTIFACTS):
        try:
            keys, flags, reached = _decide_batch(sections, ids[start : start + BATCH_ARTIFACTS], minimum, counting)
            _write(sections, keys, flags, tally)
            capped += reached
        except Exception:
            errors += 1
            log.exception("artifacts: template detection failed for one batch of artifacts")
    if capped:
        log.info("artifacts: template detection stopped at %d neighbours for %d sections", LISTED_CAP, capped)
    log.info("artifacts: template detection changed %d section flags", tally[0])
    return {"status": "done", "changed": tally[0], "errors": errors}


def _decide_batch(
    sections: Any, artifact_ids: list[str], minimum: int, counting: dict[str, Any]
) -> tuple[list[tuple[str, str, int, int]], list[bool], int]:
    keys: list[tuple[str, str, int, int]] = []
    flags: list[bool] = []
    capped = 0
    listed = first_listed(minimum)
    rows = sections.template_counts(artifact_ids=artifact_ids, listed=listed, **counting)
    while rows:
        pending = []
        for row in rows:
            key = (row["artifact_id"], row["page_id"], int(row["ordinal"]), int(row["generation"]))
            verdict = decide(int(row["within"]), int(row["artifacts"]), listed, minimum)
            if verdict == MORE:
                pending.append(key)
                continue
            if verdict == CLEAR and int(row["within"]) >= LISTED_CAP:
                capped += 1
            keys.append(key)
            flags.append(verdict == FLAGGED)
        if not pending:
            break
        listed = min(LISTED_CAP, listed * 2)
        rows = sections.template_counts(keys=pending, listed=listed, **counting)
    return keys, flags, capped


def _in_memory(sections: Any, config: EmbeddingsConfig, minimum: int) -> dict[str, Any]:
    from src.artifacts import section_vectors

    try:
        snapshot = section_vectors.load(sections, config.fingerprint, config.dimensions)
    except section_vectors.Unavailable as exc:
        log.info("artifacts: template detection skipped: %s", exc)
        return {"status": "waiting"}
    flags = section_vectors.template_flags(snapshot, minimum, nearby_template_similarity())
    keys = list(
        zip(
            snapshot.ids.tolist(),
            snapshot.pages.tolist(),
            [int(o) for o in snapshot.ordinals.tolist()],
            [int(g) for g in snapshot.section_generations.tolist()],
            strict=True,
        )
    )
    tally = [0]
    _write(sections, keys, [bool(f) for f in flags.tolist()], tally)
    log.info("artifacts: template detection changed %d section flags", tally[0])
    return {"status": "done", "changed": tally[0]}
