"""Which model did an extractor actually resolve to?

Separate from ``extract.py`` because it reaches for a PRIVATE attribute and
that deserves to be quarantined in one visible place rather than repeated in
both drivers.

``connectors.llm.base.StructuredExtractor`` is a behavioural protocol: it
declares ``extract_json`` and nothing else, so there is no public accessor
for the model an extractor settled on. Every shipped provider
(``AnthropicExtractor``, ``OpenAICompatExtractor``, ``VertexExtractor``)
stores it as ``self._model``.

This matters because the two drivers must record the model that ACTUALLY ran,
not the one the operator asked for. ``create_extractor_from_env_or_config``
falls back to an env-credential extractor on its own ``DEFAULT_MODEL`` when
instance.yaml has no ``ai:`` block, silently ignoring
``session_analysis.model``. A row that names the requested model in that case
is a lie, and it is a lie that propagates: ``session_facets.model``, the
``llm_calls`` provenance beside it, and the cost the backfill estimate quotes
all key off this string.

``model`` is tried before ``_model`` so that a provider which later exposes a
public attribute is picked up without touching this file.
"""

from __future__ import annotations

from typing import Any


def extractor_model(extractor: Any) -> str:
    """The model an extractor resolved to, or ``""`` if it will not say."""
    for attr in ("model", "_model"):
        value = getattr(extractor, attr, None)
        if isinstance(value, str) and value:
            return value
    return ""
