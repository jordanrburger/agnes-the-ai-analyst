from __future__ import annotations

from typing import Any

from src.artifacts.errors import ArtifactError, _Coded

REPORT = "report"
STARTER_KINDS = (REPORT,)
FALLBACK_CONTENT_SYSTEM = "agnes/decision-report@1"
NOT_CONFIGURED = "not configured"

_SECTIONS = (
    ("Decision", "State the decision, who owns it and by when it is needed."),
    ("Recommendation", "One sentence: what to do."),
    ("Key numbers", None),
    ("Evidence", None),
    ("Options and trade-offs", "The alternatives that were weighed and why the recommendation wins."),
    ("Risks and open questions", "What could change the answer."),
    ("Provenance", None),
)


class UnknownStarter(_Coded):
    CODE = "artifact_starter_unknown"
    STATUS = 404


def _html_body() -> str:
    parts = ["<h1>Decision report</h1>", "<p>Describe the decision in one sentence.</p>"]
    for title, prompt in _SECTIONS:
        parts.append(f"<h2>{title}</h2>")
        if title == "Key numbers":
            parts.append(f'<agnes-kpi query="key_number_1" value="value" label="Key number 1" format="number">{NOT_CONFIGURED}</agnes-kpi>')
            parts.append(f'<agnes-kpi query="key_number_2" value="value" label="Key number 2" format="number">{NOT_CONFIGURED}</agnes-kpi>')
        elif title == "Evidence":
            parts.append(f'<agnes-chart query="trend" type="line" x="period" y="value">{NOT_CONFIGURED}</agnes-chart>')
            parts.append(f'<agnes-table query="detail">{NOT_CONFIGURED}</agnes-table>')
        elif title == "Provenance":
            parts.append(f'<agnes-provenance query="key_number_1">{NOT_CONFIGURED}</agnes-provenance>')
        else:
            parts.append(f"<p>{prompt}</p>")
    return "\n".join(parts)


def skeleton_html() -> str:
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        "<title>Decision report</title>\n"
        '<script src="/_static/chart.umd.min.js"></script>\n'
        '<script src="/_static/agnes-components.js"></script>\n'
        f"</head>\n<body>\n{_html_body()}\n</body>\n</html>\n"
    )


def skeleton_markdown() -> str:
    lines = ["# Decision report", "", "Describe the decision in one sentence.", ""]
    for title, prompt in _SECTIONS:
        lines.append(f"## {title}")
        lines.append("")
        lines.append(prompt or f"Numbers, charts and tables go here ({NOT_CONFIGURED} until queries are added).")
        lines.append("")
    return "\n".join(lines)


def _design_system(ref: str, design_systems: Any) -> tuple[str | None, str | None]:
    from src.artifacts.service import ArtifactsService

    try:
        return ArtifactsService._check_design_system_ref(ref, design_systems), None
    except ArtifactError:
        return None, f"The recommended design system {ref} is not available to you, so none was applied."


def _content_system(ref: str, viewer: str | None) -> str | None:
    from src.content_systems import resolve

    try:
        found = resolve.resolve(ref, viewer or "")
    except resolve.ContentSystemError:
        return None
    return found.ref if found.content_kind == "structure" else None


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
    content_ref = _content_system(recommended_content, viewer) if recommended_content else None
    if recommended_content and content_ref is None:
        notes.append(
            f"The recommended content system {recommended_content} is not available to you, "
            f"so {FALLBACK_CONTENT_SYSTEM} was used."
        )
    if content_ref is None:
        content_ref = _content_system(FALLBACK_CONTENT_SYSTEM, viewer)
    return {
        "kind": kind,
        "design_system": design_ref,
        "content_system": content_ref,
        "notes": notes,
        "skeleton_html": skeleton_html(),
        "skeleton_markdown": skeleton_markdown(),
        "queries": [],
    }
