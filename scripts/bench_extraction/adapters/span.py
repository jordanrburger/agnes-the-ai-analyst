"""Span-model adapter -- one checkpoint, the existing GLiNER arm's behaviour.

Wraps `GlinerArm` rather than duplicating it: chunk-by-chunk feeding, quotes
sliced from character offsets, ontology-typed endpoint validation and the
confidence floors are all already tested there. This adds the parameterisation
the registry needs, and nothing else.
"""

from __future__ import annotations

from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.gliner import GlinerArm
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import GlinerSchema


class SpanAdapter:
    def __init__(
        self,
        *,
        schema: GlinerSchema,
        model: Any,
        checkpoint: str,
        entity_confidence: float,
        attr_confidence: float,
        device: str = "cpu",
        name: str = "span",
    ) -> None:
        self.name = name
        self.entity_confidence = float(entity_confidence)
        self.attr_confidence = float(attr_confidence)
        self._arm = GlinerArm(
            schema=schema,
            model=model,
            device=device,
            entity_confidence=self.entity_confidence,
            attr_confidence=self.attr_confidence,
            model_name=checkpoint,
        )

    def run(self, doc: Document) -> ArmResult:
        return self._arm.run(doc)


def load_span_model(checkpoint: str, *, device: str = "cpu") -> Any:
    """Resolve a checkpoint id to a loaded model. One place to extend when a
    second span-model library appears; lazy so the fast tests never import it.
    """
    from gliner2 import AutoExtractor

    return AutoExtractor.from_pretrained(checkpoint)
