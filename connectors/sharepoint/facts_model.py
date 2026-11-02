from __future__ import annotations


def model() -> str:
    from src.anonymization_ner import routed_extraction_model

    return routed_extraction_model(raw_model())


def raw_model() -> str:
    try:
        from app.instance_config import get_value

        value = get_value("extraction", "facts", "model", default="")
    except Exception:
        return ""
    return value.strip() if isinstance(value, str) and value.strip() else ""


def legacy_model() -> str:
    from src.anonymization_ner import extraction_legacy_model

    return extraction_legacy_model(raw_model())
