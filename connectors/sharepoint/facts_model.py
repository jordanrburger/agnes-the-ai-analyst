from __future__ import annotations


def model() -> str:
    """The model for this pass.

    ``extraction.facts.model`` wins when set (a pass over a whole corpus is
    the one place an operator may legitimately want a different tier from
    the anonymizer's); otherwise the SAME resolution
    ``src.anonymization_ner.default_model`` performs —
    ``corporate_memory.extraction.model`` then ``extraction.model``, tier
    names resolved by the shared factory — defaulting to Haiku.
    """
    from src.anonymization_ner import routed_extraction_model

    return routed_extraction_model(raw_model())


def raw_model() -> str:
    try:
        from app.instance_config import get_value

        value = get_value("extraction", "facts", "model", default="")
    except Exception:  # noqa: BLE001
        return ""
    return value.strip() if isinstance(value, str) and value.strip() else ""


def legacy_model() -> str:
    from src.anonymization_ner import extraction_legacy_model

    return extraction_legacy_model(raw_model())
