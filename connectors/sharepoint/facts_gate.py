from __future__ import annotations


def ontology_saved() -> bool:
    from connectors.sharepoint.facts_extraction import _ontology_models

    return bool(_ontology_models())


def facts_waiting_for_ontology() -> bool:
    from connectors.sharepoint.facts_extraction import facts_extraction_enabled

    return facts_extraction_enabled() and not ontology_saved()


def chained_pass_skip() -> str | None:
    from connectors.sharepoint.facts_extraction import facts_extraction_enabled, facts_surface_enabled

    if not facts_extraction_enabled():
        return ""
    if not facts_surface_enabled():
        return (
            "facts extraction: extraction.facts.enabled is on but graph.enabled is off — "
            "skipping the pass rather than writing claims no surface can serve"
        )
    if facts_waiting_for_ontology():
        return "facts extraction: no ontology saved yet — skipping the pass, nothing is spent"
    return None


def streamed_pass_ready() -> bool:
    from connectors.sharepoint.facts_extraction import facts_extraction_readiness

    usable, _error = facts_extraction_readiness()
    return usable and not facts_waiting_for_ontology()
