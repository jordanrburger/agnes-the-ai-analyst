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


class _SharedArm:
    """A declared model built once per bench run, shared by every model that
    names it -- itself, and any stage that uses it as its `base`.

    Memoised per document, so `haiku` and `haiku+jev-gate` in one run score the
    SAME Haiku output. Without this each stage re-ran its own base, and a stage
    was compared against a different sample of the base model than the one it
    judged: its effect was confounded with the base's run-to-run variance (the
    Haiku arm's edge F1 moved 0.49 -> 0.38 between two runs of the same corpus),
    and every base pass was paid for again. A failure is memoised too, so every
    model sharing a base skips the same document rather than some retrying it.

    Each model's reported `cost_usd` and `seconds` still include its base's:
    they are what that model costs run ALONE, which is the figure to compare
    models by. They are per-model figures, not a breakdown of one run -- rows
    sharing a base must not be summed, or the base is counted once per row.
    """

    def __init__(self, arm: Arm) -> None:
        self._arm = arm
        self.name = arm.name
        self._by_doc: dict[str, Any] = {}

    def run(self, doc: Any) -> Any:
        if doc.doc_id not in self._by_doc:
            try:
                self._by_doc[doc.doc_id] = self._arm.run(doc)
            except Exception as exc:  # noqa: BLE001 - re-raised below, to every caller
                self._by_doc[doc.doc_id] = exc
        outcome = self._by_doc[doc.doc_id]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def build_arm(
    spec: ModelSpec,
    *,
    schema: GlinerSchema,
    ontology_yaml: Path,
    registry: dict[str, ModelSpec] | None = None,
    shared: dict[str, Arm] | None = None,
) -> Arm:
    """Build one declared model.

    `registry` is needed only by adapters that wrap another declared model
    (`jev`), to look their base model up. `shared`, when given, makes every
    extracting model a single memoised instance for the run -- see `_SharedArm`.
    Stages are never shared themselves: they carry corpus-level state
    (`finalize`) that a memo would hide.
    """
    if shared is not None and spec.key in shared:
        return shared[spec.key]
    arm = _build(spec, schema=schema, ontology_yaml=ontology_yaml, registry=registry, shared=shared)
    if shared is not None and spec.adapter != "jev":
        arm = shared[spec.key] = _SharedArm(arm)
    return arm


def _build(
    spec: ModelSpec,
    *,
    schema: GlinerSchema,
    ontology_yaml: Path,
    registry: dict[str, ModelSpec] | None,
    shared: dict[str, Arm] | None,
) -> Arm:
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
    if spec.adapter == "jev":
        from scripts.bench_extraction.adapters.jev import (
            DEFAULT_GATE_THRESHOLD,
            DEFAULT_MERGE_THRESHOLD,
            JevAdapter,
        )

        base_key = _require(spec, "base")
        if registry is None or base_key not in registry:
            raise BenchError(f"model {spec.key!r}: base model {base_key!r} is not declared in the registry")
        if registry[base_key].adapter == "jev":
            raise BenchError(f"model {spec.key!r}: a jev stage cannot wrap another jev stage ({base_key!r})")
        return JevAdapter(
            base=build_arm(
                registry[base_key], schema=schema, ontology_yaml=ontology_yaml, registry=registry, shared=shared
            ),
            stages=_require(spec, "stages"),
            name=spec.key,
            gate_threshold=spec.config.get("gate_threshold", DEFAULT_GATE_THRESHOLD),
            merge_threshold=spec.config.get("merge_threshold", DEFAULT_MERGE_THRESHOLD),
            linkage=spec.config.get("linkage"),
        )
    raise BenchError(f"unknown adapter {spec.adapter!r} for model {spec.key!r}; known adapters: span, llm, jev")
