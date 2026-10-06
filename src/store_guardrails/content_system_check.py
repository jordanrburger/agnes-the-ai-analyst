from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.content_systems.render import MAX_SKILL_MD_BYTES, STORE_SKILL_HEADER, render_skill_md
from src.content_systems.schema import MAX_PAYLOAD_BYTES, PayloadError, content_kind, validate_payload

PAYLOAD_FILE = "content-system.json"
SKILL_FILE = "SKILL.md"
SYNTH_MANIFEST = Path(".claude-plugin") / "plugin.json"
JUNK_NAMES = {".DS_Store"}


def _issue(file: str, code: str, hint: str) -> dict[str, Any]:
    return {"file": file, "field": "content_system", "code": code, "hint": hint}


def _is_junk(rel: Path) -> bool:
    return any(part == "__MACOSX" or part.startswith("._") or part in JUNK_NAMES for part in rel.parts)


def _files(root: Path) -> list[Path]:
    return sorted(p.relative_to(root) for p in root.rglob("*") if p.is_file() and not _is_junk(p.relative_to(root)))


def carries_payload(root: Path) -> bool:
    return root.is_dir() and any(not _is_junk(p.relative_to(root)) for p in root.rglob(PAYLOAD_FILE))


def payload_kind(root: Path) -> str | None:
    if not root.is_dir():
        return None
    for path in sorted(root.rglob(PAYLOAD_FILE)):
        if _is_junk(path.relative_to(root)):
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "structure"
        return content_kind(raw) if isinstance(raw, dict) else "structure"
    return None


def kind_change_issue(previous_root: Path, incoming_root: Path) -> dict[str, Any] | None:
    before = payload_kind(previous_root)
    if before is None or payload_kind(incoming_root) == before:
        return None
    return _issue(
        "<upload>",
        "content_system_kind_changed",
        f"This Store item is a {'writing style' if before == 'style' else 'document type'}; "
        "a new version cannot change that. Publish a new Store item instead.",
    )


def _baked_name_line(skill_name: str) -> re.Pattern[str]:
    return re.compile(
        rf'^name: "?{re.escape(skill_name)}(?:__archived__\d+)?-by-[a-z0-9][a-z0-9-]*"?$',
        re.MULTILINE,
    )


def _unbake(text: str, skill_name: str) -> str:
    return _baked_name_line(skill_name).sub(f"name: {json.dumps(skill_name)}", text, count=1)


def _payload_issues(path: Path, rel: str) -> tuple[dict | None, list[dict[str, Any]]]:
    raw_bytes = path.read_bytes()
    if len(raw_bytes) > MAX_PAYLOAD_BYTES:
        return None, [
            _issue(rel, "content_system_too_large", f"{PAYLOAD_FILE} must be at most {MAX_PAYLOAD_BYTES} bytes.")
        ]
    try:
        return validate_payload(json.loads(raw_bytes.decode("utf-8"))), []
    except (UnicodeDecodeError, ValueError) as exc:
        findings = exc.findings if isinstance(exc, PayloadError) else []
        hint = "; ".join(f"{f['path'] or '(payload)'}: {f['message']}" for f in findings) or str(exc)
        return None, [_issue(rel, "content_system_invalid", f"{PAYLOAD_FILE} is not a valid content system: {hint}")]


def _skill_md_issues(skill_md: Path, payload: dict, rel: str, *, baked: bool) -> list[dict[str, Any]]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    if len(text.encode("utf-8")) > MAX_SKILL_MD_BYTES:
        return [_issue(rel, "content_system_too_large", f"SKILL.md must be at most {MAX_SKILL_MD_BYTES} bytes.")]
    expected = render_skill_md(payload, STORE_SKILL_HEADER)
    matches = (_unbake(text, payload["skill"]["name"]) if baked else text) == expected
    if not matches:
        return [
            _issue(
                rel,
                "content_system_skill_md_mismatch",
                "SKILL.md must be exactly the text generated from content-system.json; publish the payload "
                "through the content-system endpoint instead of editing SKILL.md.",
            )
        ]
    return []


def inspect_upload(extracted_root: Path) -> list[dict[str, Any]]:
    if not carries_payload(extracted_root):
        return []
    files = _files(extracted_root)
    payloads = [f for f in files if f.name == PAYLOAD_FILE]
    skill_mds = [f for f in files if f.name == SKILL_FILE]
    if len(payloads) != 1 or len(skill_mds) != 1 or payloads[0].parent != skill_mds[0].parent:
        return [
            _issue(
                "<upload>",
                "content_system_layout",
                "A content system is exactly one SKILL.md next to one content-system.json, and nothing else.",
            )
        ]
    extras = [str(f) for f in files if f not in (payloads[0], skill_mds[0])]
    if extras:
        return [
            _issue(
                extras[0],
                "content_system_extra_file",
                "A content system carries no other files (no scripts, agents or extra skills).",
            )
        ]
    payload, issues = _payload_issues(extracted_root / payloads[0], str(payloads[0]))
    if payload is None:
        return issues
    return _skill_md_issues(extracted_root / skill_mds[0], payload, str(skill_mds[0]), baked=False)


def check(plugin_dir: Path, type_: str) -> dict[str, Any]:
    if not carries_payload(plugin_dir):
        return {"status": "pass", "issues": []}
    if type_ != "skill":
        return {
            "status": "fail",
            "issues": [_issue("<plugin>", "content_system_wrong_type", "Only a skill can carry a content system.")],
        }
    files = _files(plugin_dir)
    skill_dirs = sorted({f.parts[1] for f in files if len(f.parts) >= 3 and f.parts[0] == "skills"})
    allowed: set[Path] = {SYNTH_MANIFEST}
    if len(skill_dirs) == 1:
        allowed |= {Path("skills") / skill_dirs[0] / SKILL_FILE, Path("skills") / skill_dirs[0] / PAYLOAD_FILE}
    issues: list[dict[str, Any]] = []
    if len(skill_dirs) != 1:
        issues.append(_issue("skills/", "content_system_layout", "A content system is exactly one skill."))
    extras = [f for f in files if f not in allowed]
    if extras:
        issues.append(
            _issue(
                str(extras[0]),
                "content_system_extra_file",
                "A content system carries only SKILL.md and content-system.json.",
            )
        )
    base = plugin_dir / "skills" / skill_dirs[0] if len(skill_dirs) == 1 else None
    if base is not None and not ((base / SKILL_FILE).is_file() and (base / PAYLOAD_FILE).is_file()):
        issues.append(
            _issue(
                f"skills/{skill_dirs[0]}/",
                "content_system_layout",
                "A content system is exactly one SKILL.md next to one content-system.json.",
            )
        )
    if issues or base is None:
        return {"status": "fail", "issues": issues}
    payload, issues = _payload_issues(base / PAYLOAD_FILE, f"skills/{skill_dirs[0]}/{PAYLOAD_FILE}")
    if payload is not None:
        issues = _skill_md_issues(base / SKILL_FILE, payload, f"skills/{skill_dirs[0]}/{SKILL_FILE}", baked=True)
    return {"status": "fail" if issues else "pass", "issues": issues}
