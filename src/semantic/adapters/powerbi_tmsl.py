from __future__ import annotations

import logging

from src.semantic.powerbi_tmsl import PowerBiModelError, convert_tmsl

logger = logging.getLogger(__name__)


class PowerBiTmslAdapter:
    default_glob = "**/model.bim"

    def extract(self, config: dict) -> list[str]:
        from src.semantic.document_validation import ossie_0_3_enabled

        if not ossie_0_3_enabled():
            raise ValueError(
                "Power BI import is switched off: it is part of Ossie 0.3.0 support (semantic_layer.ossie_0_3_enabled)"
            )
        documents: list[str] = []
        for index, text in enumerate(config.get("documents") or []):
            try:
                result = convert_tmsl(text)
            except PowerBiModelError as exc:
                raise ValueError(f"Power BI model {index + 1}: {exc}") from exc
            for note in result.notes:
                logger.info("Power BI import: %s", note)
            documents.append(result.to_yaml())
        return documents
