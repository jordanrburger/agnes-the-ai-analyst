from __future__ import annotations

GUIDELINES_PAGE = "/documentation/skill-guidelines"
_LEGACY_PAGE = "/docs/skill-guidelines"

_RULE_ANCHORS: dict[str, str] = {
    "SL002": "sl002-bloat",
    "SL010": "sl010-craft-review",
    "SL011": "sl011-trigger-phrase",
    "SL012": "sl012-duplicate-candidates",
}
_QUALITY_CHECK_ANCHOR = "quality-checks"


def guideline_url(rule_id: str) -> str:
    anchor = _RULE_ANCHORS.get(rule_id) or (_QUALITY_CHECK_ANCHOR if rule_id.startswith("QC-") else None)
    return f"{GUIDELINES_PAGE}#{anchor}" if anchor else GUIDELINES_PAGE


def current_doc_url(rule_id: str, stored: str | None) -> str:
    if stored and stored.split("#", 1)[0] == _LEGACY_PAGE:
        return guideline_url(rule_id)
    return stored or ""
