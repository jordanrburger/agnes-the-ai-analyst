"""Models are declared, not written.

    models:
      gliner25: { adapter: span, checkpoint: fastino/gliner2.5-multi-v1,
                  entity_confidence: 0.5, attr_confidence: 0.5 }

Adding a model is a config entry. Adding a CATEGORY of model is one adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_extraction.arms.base import Arm
from scripts.bench_extraction.errors import BenchError
from scripts.bench_extraction.ontology import GlinerSchema


@dataclass(frozen=True)
class ModelSpec:
    key: str
    adapter: str
    config: dict[str, Any]


def load_registry(path: Path) -> dict[str, ModelSpec]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, ModelSpec] = {}
    for key, entry in (raw.get("models") or {}).items():
        entry = dict(entry or {})
        adapter = str(entry.pop("adapter", "")).strip()
        out[key] = ModelSpec(key=key, adapter=adapter, config=entry)
    return out


def _require(spec: ModelSpec, field_name: str) -> Any:
    """A declared model missing a required config key must name itself and
    the missing key in a clean, user-facing failure -- not the bare KeyError
    that used to escape straight past `main`'s `except (BenchError,
    OntologyMismatch)` as the one un-clean CLI failure on this branch.
    """
    try:
        return spec.config[field_name]
    except KeyError:
        raise BenchError(
            f"model {spec.key!r} (adapter={spec.adapter!r}) is missing required config key {field_name!r}"
        ) from None


def build_arm(spec: ModelSpec, *, schema: GlinerSchema, ontology_yaml: Path) -> Arm:
    if spec.adapter == "span":
        from scripts.bench_extraction.adapters.span import SpanAdapter, load_span_model
        from scripts.bench_extraction.arms.gliner import DEFAULT_ATTR_CONFIDENCE, DEFAULT_ENTITY_CONFIDENCE

        checkpoint = _require(spec, "checkpoint")
        device = spec.config.get("device", "cpu")
        return SpanAdapter(
            schema=schema,
            model=load_span_model(checkpoint, device=device),
            checkpoint=checkpoint,
            # Not re-declared as separate literal defaults here (finding 8):
            # importing the arm's own tuned floors keeps the registry from
            # silently drifting out of step if those floors are ever revised.
            entity_confidence=spec.config.get("entity_confidence", DEFAULT_ENTITY_CONFIDENCE),
            attr_confidence=spec.config.get("attr_confidence", DEFAULT_ATTR_CONFIDENCE),
            device=device,
            name=spec.key,
        )
    if spec.adapter == "llm":
        from scripts.bench_extraction.adapters.llm import LlmAdapter, build_client

        return LlmAdapter(
            ontology_yaml=ontology_yaml,
            client=build_client(spec.config.get("provider", "anthropic")),
            model=_require(spec, "model"),
            name=spec.key,
        )
    raise BenchError(f"unknown adapter {spec.adapter!r} for model {spec.key!r}; known adapters: span, llm")
