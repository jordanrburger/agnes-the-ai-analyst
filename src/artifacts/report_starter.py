from __future__ import annotations

import html
import re
from typing import Any

from src.artifacts.errors import ArtifactError, _Coded

REPORT = "report"
STARTER_KINDS = (REPORT,)
FALLBACK_CONTENT_SYSTEM = "agnes/decision-report@1"
NOT_CONFIGURED = "not configured"

STATUS_SECTION = "status"
VERIFICATION_SECTION = "provenance"
LEAD = "Describe the decision in one sentence."

_KPIS = (
    f'<agnes-kpi query="key_number_1" value="value" label="Key number 1" format="number">{NOT_CONFIGURED}</agnes-kpi>',
    f'<agnes-kpi query="key_number_2" value="value" label="Key number 2" format="number">{NOT_CONFIGURED}</agnes-kpi>',
)
_CHART = f'<agnes-chart query="trend" type="line" x="period" y="value">{NOT_CONFIGURED}</agnes-chart>'
_TABLE = f'<agnes-table query="detail">{NOT_CONFIGURED}</agnes-table>'
_PROVENANCE = f'<agnes-provenance query="key_number_1">{NOT_CONFIGURED}</agnes-provenance>'


class UnknownStarter(_Coded):
    CODE = "artifact_starter_unknown"
    STATUS = 404


_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_GROUPS = (
    (STATUS_SECTION, ('<div class="agnes-grid">', *_KPIS, "</div>", _CHART), "Key numbers and the trend chart"),
    (VERIFICATION_SECTION, (_TABLE, _PROVENANCE), "The detail table and the provenance line"),
)


def _starting_sections(payload: dict | None) -> list[dict]:
    if not payload:
        return []
    return [
        s
        for s in payload.get("sections") or []
        if s.get("presence") == "required" and not s.get("variant") and _ID_RE.match(str(s.get("id") or ""))
    ]


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _prompt(section: dict) -> str:
    return _text(section.get("answers") or section["title"])


def _unplaced(ids: set[str]) -> list[tuple[str, tuple[str, ...], str]]:
    return [group for group in _GROUPS if group[0] not in ids]


def skeleton_html(sections: list[dict]) -> str:
    ids = {s["id"] for s in sections}
    body = ["<h1>Decision report</h1>", f"<p>{LEAD}</p>"]
    for _, components, _ in _unplaced(ids):
        body.extend(components)
    for section in sections:
        body.append(f"<!-- cs:{section['id']} -->")
        body.append(f"<h2>{_text(section['title'])}</h2>")
        body.append(f"<p>{_prompt(section)}</p>")
        for anchor, components, _ in _GROUPS:
            if anchor == section["id"]:
                body.extend(components)
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        "<title>Decision report</title>\n"
        '<script src="/_static/chart.umd.min.js"></script>\n'
        '<script src="/_static/agnes-components.js"></script>\n'
        "</head>\n<body>\n" + "\n".join(body) + "\n</body>\n</html>\n"
    )


def skeleton_markdown(sections: list[dict]) -> str:
    ids = {s["id"] for s in sections}
    lines = ["# Decision report", "", LEAD, ""]
    for _, _, label in _unplaced(ids):
        lines.extend([f"{label}: {NOT_CONFIGURED}.", ""])
    for section in sections:
        lines.extend([f"<!-- cs:{section['id']} -->", f"## {_text(section['title'])}", "", _prompt(section), ""])
        for anchor, _, label in _GROUPS:
            if anchor == section["id"]:
                lines.extend([f"{label}: {NOT_CONFIGURED}.", ""])
    return "\n".join(lines)


def _design_system(ref: str, design_systems: Any) -> tuple[str | None, str | None]:
    from src.artifacts.service import ArtifactsService

    try:
        return ArtifactsService._check_design_system_ref(ref, design_systems), None
    except ArtifactError:
        return None, f"The recommended design system {ref} is not available to you, so none was applied."


def _content_system(ref: str, viewer: str | None) -> Any:
    from src.content_systems import resolve

    try:
        found = resolve.resolve(ref, viewer or "")
    except resolve.ContentSystemError:
        return None
    return found if found.content_kind == "structure" else None


def resolve_artifact_starter(kind: str, actor: Any, *, design_systems: Any = None) -> dict:
    if kind not in STARTER_KINDS:
        raise UnknownStarter(f"no such artifact starter: {kind}", hint=f"available: {', '.join(STARTER_KINDS)}")
    from app.instance_config import get_value
    from src.artifacts.service import ArtifactsService

    viewer = ArtifactsService.content_system_viewer(actor)
    recommended_design = str(get_value("artifacts", "reports", "recommended_design_system", default="") or "").strip()
    recommended_content = str(get_value("artifacts", "reports", "recommended_content_system", default="") or "").strip()
    notes: list[str] = []
    design_ref = None
    if recommended_design:
        if design_systems is None:
            from src.repositories import design_systems_repo

            design_systems = design_systems_repo()
        design_ref, note = _design_system(recommended_design, design_systems)
        if note:
            notes.append(note)
    content = _content_system(recommended_content, viewer) if recommended_content else None
    if recommended_content and content is None:
        notes.append(
            f"The recommended content system {recommended_content} is not available to you, "
            f"so {FALLBACK_CONTENT_SYSTEM} was used."
        )
    if content is None:
        content = _content_system(FALLBACK_CONTENT_SYSTEM, viewer)
    sections = _starting_sections(content.payload if content else None)
    return {
        "kind": kind,
        "design_system": design_ref,
        "content_system": content.ref if content else None,
        "notes": notes,
        "skeleton_html": skeleton_html(sections),
        "skeleton_markdown": skeleton_markdown(sections),
        "queries": [],
    }
