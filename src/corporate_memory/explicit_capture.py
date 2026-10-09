from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from app.instance_config import get_memory_config
from src.anonymization import find_contact_details, redact_contact_details
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import use_pg

logger = logging.getLogger(__name__)

SUBJECT_MAX_CHARS = 80
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


@dataclass(frozen=True)
class PreparedStatement:
    subject: str
    statement: str
    pii_findings: list[str]
    directive_findings: list[dict]


def organization_capture_available() -> bool:
    try:
        return get_memory_config() is not None and bool(use_pg())
    except Exception:
        logger.exception("explicit capture: availability could not be resolved; treating it as unavailable")
        return False


def _subject(statement: str) -> str:
    first = _SENTENCE_END.split(statement, maxsplit=1)[0].strip()
    if len(first) <= SUBJECT_MAX_CHARS:
        return first
    cut = first[:SUBJECT_MAX_CHARS].rsplit(" ", 1)[0]
    return (cut or first[:SUBJECT_MAX_CHARS]).rstrip(" ,;:")


def prepare_statement(content: str) -> PreparedStatement:
    text = " ".join((content or "").split())
    statement = redact_contact_details(text)
    return PreparedStatement(
        subject=_subject(statement),
        statement=statement,
        pii_findings=list(dict.fromkeys(find_contact_details(text))),
        directive_findings=[finding.to_dict() for finding in scan_for_agent_directives(statement)],
    )
