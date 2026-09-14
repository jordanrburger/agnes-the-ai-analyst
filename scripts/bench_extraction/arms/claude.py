"""A0 -- the production extractor, called offline with an injected client.

Everything load-bearing is IMPORTED, never reimplemented: the prompt, the
ontology rendering, the user-message builder, the _Work/_Extractor pair and
extract_one itself (which owns the cache lookup, the verbatim check, the
zero-token deterministic repair and the retry policy). A re-implementation
here would make the baseline a strawman and void the comparison (spec 3).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document


def build_system_prompt_for_bench(ontology_yaml: Path) -> str:
    from connectors.sharepoint.facts_extraction import build_system_prompt
    from connectors.sharepoint.facts_prompt import resolve_extraction_prompt
    from scripts.bench_extraction.ontology import load_model, render_for_llm

    prompt_text, _origin = resolve_extraction_prompt()
    return build_system_prompt(prompt_text, render_for_llm(load_model(ontology_yaml)))


class ClaudeArm:
    name = "A0"

    def __init__(self, *, system_prompt: str, client: Any, model: str, retry_mode: str = "on_gate_fail") -> None:
        from connectors.sharepoint.facts_extraction import _Extractor

        self._model = model
        self._retry_mode = retry_mode
        self._extractor = _Extractor(system_prompt=system_prompt, model=model, client=client)

    def run(self, doc: Document) -> ArmResult:
        from connectors.sharepoint.facts_extraction import _Work, build_user_message, extract_one

        metadata = {"doc_id": doc.doc_id, "name": doc.name, "path": doc.path}
        work = _Work(
            file_id=doc.doc_id,
            doc_id=doc.doc_id,
            collection_id="bench",
            filename=doc.name,
            path=doc.path,
            sha256=doc.doc_id.split(":", 1)[-1],
            chunk_texts=doc.chunk_texts,
            tabular=False,
            mapping={},
            user_message=build_user_message(metadata, doc.text),
        )
        before = self._usage()
        started = time.perf_counter()
        outcome = extract_one(self._extractor, work, retry_mode=self._retry_mode)
        elapsed = time.perf_counter() - started
        after = self._usage()
        delta = {k: after[k] - before[k] for k in after}

        return ArmResult(
            nodes=list(getattr(outcome, "nodes", []) or []),
            edges=list(getattr(outcome, "edges", []) or []),
            input_tokens=delta["input_tokens"],
            output_tokens=delta["output_tokens"],
            cache_read_tokens=delta["cache_read_input_tokens"],
            cache_creation_tokens=delta["cache_creation_input_tokens"],
            calls=delta["calls"],
            seconds=elapsed,
            model=self._model,
        )

    #: The four token kinds the real extractor accounts for, plus the call
    #: count. Cache tokens are NOT optional here: `_Extractor` sets a
    #: `cache_control: {"type": "ephemeral"}` breakpoint on the system prompt
    #: (facts_extraction.py), so a run may genuinely cache the prompt+ontology
    #: prefix -- priced at 1.25x input to write and 0.1x to read. Dropping them
    #: would mis-state A0's cost, which is the number the hybrid arm's bar is a
    #: ratio OF. Capturing them also settles empirically whether that prefix
    #: caches at all, which the cost-levers spec left open.
    _USAGE_FIELDS = (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "calls",
    )

    def _usage(self) -> dict[str, int]:
        # `_Extractor.usage` is a plain dict (see `_empty_usage` in
        # facts_extraction.py: input_tokens/output_tokens/
        # cache_creation_input_tokens/cache_read_input_tokens/calls/
        # documents), updated under `_Extractor`'s own lock via
        # `usage_snapshot()`. Read through that accessor rather than the
        # bare attribute so a concurrent run (this arm is single-threaded,
        # but the extractor is shared machinery) never sees a half-updated
        # snapshot.
        usage = self._extractor.usage_snapshot()
        return {field: int(usage.get(field) or 0) for field in self._USAGE_FIELDS}
