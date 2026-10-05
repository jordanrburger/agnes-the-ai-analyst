from __future__ import annotations

from typing import Any

from src.anonymization import find_dialable_contact_details
from src.knowledge_directive_scan import scan_for_agent_directives

CONTACT_DETAILS = "contact_details"


def note_flags(content: str) -> list[dict[str, Any]]:
    flags = [finding.to_dict() for finding in scan_for_agent_directives(content)]
    found = find_dialable_contact_details(content)
    if found:
        flags.append({"kind": CONTACT_DETAILS, "reason": ", ".join(found), "excerpt": "", "line": 0})
    return flags
