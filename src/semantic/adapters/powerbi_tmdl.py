from __future__ import annotations

import json
import logging
from typing import Any

from src.semantic.powerbi_tmdl import tmdl_models
from src.semantic.powerbi_tmsl import PowerBiModelError, convert_tmsl

logger = logging.getLogger(__name__)

DEFAULT_GLOB = "**/*.tmdl"


def _files(config: dict) -> list[tuple[str, str]]:
    raw: Any = config.get("files")
    if isinstance(raw, dict):
        return [(str(path), text) for path, text in raw.items() if isinstance(text, str)]
    if isinstance(raw, list):
        files: list[tuple[str, str]] = []
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("text"), str):
                files.append((item["path"], item["text"]))
            elif isinstance(item, (tuple, list)) and len(item) == 2 and all(isinstance(x, str) for x in item):
                files.append((item[0], item[1]))
        return files
    return []


class PowerBiTmdlAdapter:
    default_glob = DEFAULT_GLOB

    def extract(self, config: dict) -> list[str]:
        from src.semantic.document_validation import ossie_0_3_enabled

        if not ossie_0_3_enabled():
            raise ValueError(
                "Power BI import is switched off: it is part of Ossie 0.3.0 support (semantic_layer.ossie_0_3_enabled)"
            )
        try:
            models = tmdl_models(_files(config))
        except PowerBiModelError as exc:
            raise ValueError(f"Power BI TMDL: {exc}") from exc
        if not models:
            raise ValueError("Power BI TMDL: no .tmdl model with tables was found among the files")
        documents: list[str] = []
        for model in models:
            try:
                result = convert_tmsl(json.dumps(model.tmsl), name=model.name)
            except PowerBiModelError as exc:
                raise ValueError(f"Power BI model {model.folder or model.name}: {exc}") from exc
            for note in result.notes:
                logger.info("Power BI import (%s): %s", model.name, note)
            documents.append(result.to_yaml())
        return documents
