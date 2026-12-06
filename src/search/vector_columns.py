from __future__ import annotations

from typing import Any

from src.ingest.embeddings import is_endpoint_key, key_dimension, search_vector_key

ENDPOINT_TAG = "strpos({column}, '#') > 0"


def column_counts(model: str, alias: str) -> tuple[str, dict[str, Any]]:
    tag = f"{alias}.embedding_model"
    dim = key_dimension(model)
    sized = f"cardinality({alias}.embedding) = :dim"
    if not is_endpoint_key(model):
        return f"{sized} AND ({tag} IS NULL OR NOT {ENDPOINT_TAG.format(column=tag)})", {"dim": dim}
    tagged = f"right({tag}, char_length(CAST(:suffix AS text))) = :suffix"
    params: dict[str, Any] = {"suffix": f"#{dim}"}
    if search_vector_key() == model:
        tagged = f"({tagged} OR ({tag} IS NULL AND {sized}))"
        params["dim"] = dim
    return f"{alias}.embedding IS NOT NULL AND {tagged}", params
