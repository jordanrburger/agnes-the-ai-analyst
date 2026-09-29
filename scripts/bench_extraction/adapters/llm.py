"""LLM adapter — one provider, one model, the production extraction path.

Wraps `ClaudeArm`, which drives production's own `_Extractor`: the cache
lookup, the verbatim gate, the zero-token deterministic quote repair and the
retry policy are all the shipped ones. That is what keeps an LLM arm from
being a strawman version of what production actually does.

The caching posture comes with it. `_Extractor` sets `cache_control:
{"type": "ephemeral"}` on the system prompt, and every LLM model measured here
inherits that, because a cost comparison between a cached arm and an uncached
one measures the harness rather than the models.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.claude import ClaudeArm, build_system_prompt_for_bench
from scripts.bench_extraction.corpus import Document


def build_client(provider: str) -> Any:
    """One place to add a provider. Lazy import so the fast tests never need
    the SDK installed."""
    if provider == "anthropic":
        from anthropic import Anthropic

        return Anthropic()
    raise ValueError(f"unknown provider {provider!r}; known providers: anthropic")


class LlmAdapter:
    def __init__(
        self,
        *,
        ontology_yaml: Path,
        client: Any,
        model: str,
        name: str = "llm",
        retry_mode: str = "on_gate_fail",
    ) -> None:
        self.name = name
        self._arm = ClaudeArm(
            system_prompt=build_system_prompt_for_bench(ontology_yaml),
            client=client,
            model=model,
            retry_mode=retry_mode,
        )

    def run(self, doc: Document) -> ArmResult:
        return self._arm.run(doc)
