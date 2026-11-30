"""`agnes admin config export` / `agnes admin config apply` — round-trip the
server-config OVERLAY as reviewable YAML (Track D3).

The "onboard a new client via a reviewed PR" building block: `export` dumps
`GET /api/admin/server-config/overlay` (the raw, editable-section-only
instance.yaml overlay, secrets stripped) as deterministic YAML; `apply`
reads that YAML back and POSTs it through the SAME validated path the admin
UI uses (`POST /api/admin/server-config`) — section allowlisting, deep-merge,
danger-zone confirmation, and audit logging all apply exactly as they would
for a form save. A section outside the server's editable allowlist is
dropped client-side with a warning (defense-in-depth only — the server
independently rejects an unknown section with 400), and a literal
secret-shaped value is stripped before the request ever leaves this
machine: this command is for git-committed config, never for shipping real
credentials. An env-var NAME (`token_env`) or an unresolved `${VAR}`
reference is not itself a secret and is left alone.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import typer
import yaml

from cli.client import api_get, api_post
from cli.lib.terminal_text import terminal_plain
from cli.lib.user_input import read_user_text
from src.overlay_merge import deep_merge

admin_config_app = typer.Typer(help="Export/apply the server-config overlay as reviewable YAML", no_args_is_help=True)


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    if resp.status_code == 403 and detail == "super_admin_required":
        typer.echo(
            "Refused: only a super admin changes the server configuration while super admin mode is on.", err=True
        )
        raise typer.Exit(1)
    if isinstance(detail, dict) and detail.get("error") == "ai_provider_needs_acknowledgement":
        typer.echo(f"Refused: {detail.get('message')}", err=True)
        typer.echo("Run the apply again with --acknowledge-subprocessor to save them.", err=True)
        raise typer.Exit(1)
    msg = (
        detail
        if isinstance(detail, str)
        else (json.dumps(detail) if detail is not None else (resp.text or f"HTTP {resp.status_code}"))
    )
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


_MASKED_PLACEHOLDERS = frozenset({"***", "<empty>"})
_NOT_EXPORTED = "<not exported>"


def _is_env_ref(value: Any) -> bool:
    """True for an unresolved ``${VAR}`` placeholder — a pointer to an env
    var, not a cleartext secret. Mirrors the server's own
    ``app.api.admin._looks_like_env_ref``."""
    return isinstance(value, str) and value.startswith("${") and value.endswith("}")


def _scrub_secrets(value: Any, secret_patterns: list[str], warned: list[str], path: str = "") -> Any:
    """Recursively drop literal secret-shaped values before a request ever
    leaves this machine.

    ``secret_patterns`` comes from the server's own GET /server-config
    response (``secret_key_patterns``) — this is defense-in-depth, NOT the
    authoritative gate. The server enforces the section ALLOWLIST on
    write, not secret-value blocking: `POST /server-config` has always
    accepted a literal secret when an admin types one into the settings
    form (e.g. `email.smtp_password`), and `apply` must not change that —
    an admin onboarding a brand-new connector legitimately types its
    credential straight into the `connectors` section (see
    `app.api.admin._FREE_FORM_EXPORT_SECTIONS`'s docstring). This scrub is
    the only thing standing between a leftover literal secret and a
    git-committed apply file; it protects against re-applying a stale
    export, not against an admin who deliberately wants to set one.
    A key ending in ``_env`` (an env-var NAME), a ``${VAR}`` reference, or a
    boolean or numeric value is left alone — neither a boolean nor a number
    can itself be a credential, and several knobs (e.g.
    `mcp.allow_query_param_token`, `chat.max_session_tokens`) have "token"/
    "secret" substrings in their name purely by naming coincidence (the same
    reasoning as the server's own `_declared_boolean_fields()` /
    `_declared_numeric_fields()` guards).
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            child_path = f"{path}.{k}" if path else k
            k_lower = k.lower()
            matches_secret = any(p in k_lower for p in secret_patterns)
            is_secret_key = matches_secret and not k_lower.endswith("_env")
            is_masked = matches_secret and isinstance(v, str) and v in _MASKED_PLACEHOLDERS
            if is_masked or (is_secret_key and not isinstance(v, (bool, int, float)) and not _is_env_ref(v)):
                warned.append(child_path)
                continue
            out[k] = _scrub_secrets(v, secret_patterns, warned, child_path)
        return out
    if isinstance(value, list):
        return [_scrub_secrets(item, secret_patterns, warned, path) for item in value]
    return value


def _with_unexported(overlay: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    out = copy.deepcopy(overlay)
    for dotted in paths:
        if "[" in dotted:
            continue
        *parents, leaf = dotted.split(".")
        node = out
        for key in parents:
            child = node.setdefault(key, {})
            if not isinstance(child, dict):
                break
            node = child
        else:
            node.setdefault(leaf, _NOT_EXPORTED)
    return out


def _diff(before: dict, after: dict, path: str = "") -> list[dict[str, Any]]:
    """Flat path-level diff between two section dicts. Both sides have
    already been through the same secret-scrub (they come from the same
    /server-config/overlay projection and this command's own filtering), so
    no further masking is needed here."""
    rows: list[dict[str, Any]] = []
    keys = sorted(set(before.keys()) | set(after.keys()))
    for key in keys:
        new_path = f"{path}.{key}" if path else key
        b_val = before.get(key)
        a_val = after.get(key)
        if isinstance(b_val, dict) and isinstance(a_val, dict):
            rows.extend(_diff(b_val, a_val, new_path))
        elif b_val != a_val:
            rows.append({"path": new_path, "before": b_val, "after": a_val})
    return rows


@admin_config_app.command("export")
def export_config(
    out: Path | None = typer.Option(None, "--out", help="Write to this file instead of stdout"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON instead of YAML"),
) -> None:
    """Export the current server-config overlay as clean, reviewable YAML.

    Calls GET /api/admin/server-config/overlay — the raw on-disk overlay
    (not the merged, env-resolved effective config `agnes admin
    config-surface` reports), filtered to sections `apply` accepts back,
    with secret-shaped literal values already stripped server-side. The
    output is valid `agnes admin config apply` input — commit it to a
    reviewed PR to onboard a new client from a known-good baseline.

    Some values are never emitted at all — a real credential typed
    directly into a free-form section (e.g. a per-connector webhook URL
    under `connectors`) or anything that looks unambiguously like a
    credential regardless of section (a URL with an embedded token, a JWT,
    a PEM block, …). This is not a silent drop: every omitted key path is
    listed in a comment header (YAML output) and on stderr, so you know
    what to set on the target instance — in its settings editor, or as an
    allowlisted `${VAR}` reference in a credential field.

    Stored values that fail validation (`hidden_invalid_keys`) and unknown
    settings (`hidden_unknown_keys`) are also reported by path on stderr and
    in YAML comments. JSON output contains only the exported settings.
    """
    resp = api_get("/api/admin/server-config/overlay")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    sections = body.get("sections", {})
    header_lines: list[str] = []
    omitted_keys = body.get("omitted_keys", [])
    if omitted_keys:
        typer.echo(
            f"Note: {len(omitted_keys)} value(s) omitted as potentially secret — "
            f"set these on the target (settings editor, or an allowlisted ${{VAR}} in a credential field): "
            f"{', '.join(omitted_keys)}",
            err=True,
        )
        header_lines = [
            f"# agnes admin config export: {len(omitted_keys)} value(s) omitted as potentially secret.",
            "# Set these on the target (settings editor, or an allowlisted ${VAR} in a credential field):",
        ] + [f"#   - {key}" for key in omitted_keys]
    for category, reason in (
        ("hidden_invalid_keys", "stored values failed validation"),
        ("hidden_unknown_keys", "settings are not recognized"),
    ):
        paths = body.get(category, [])
        if paths:
            display_paths = [
                terminal_plain(path).replace("\n", r"\n").replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
                for path in paths
            ]
            typer.echo(f"Note: {category} ({reason}): {', '.join(display_paths)}", err=True)
            header_lines.append(f"# {category}: {reason}.")
            header_lines.extend(f"#   - {path}" for path in display_paths)
    if as_json:
        text = json.dumps(sections, indent=2, sort_keys=True) + "\n"
    else:
        text = yaml.dump(sections, default_flow_style=False, sort_keys=True)
        if header_lines:
            text = "\n".join(header_lines) + "\n" + text
    if out:
        out.write_text(text, encoding="utf-8")
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(text, nl=False)


def _drop_retired_keys(sections: dict[str, Any], retired: list[str]) -> list[str]:
    skipped: list[str] = []
    for dotted in retired:
        path = dotted.split(".")
        node: Any = sections
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and path[-1] in node and node[path[-1]] is not None:
            del node[path[-1]]
            skipped.append(dotted)
    return skipped


@admin_config_app.command("apply")
def apply_config(
    file: Path = typer.Argument(..., help="YAML file previously produced by `agnes admin config export`"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what the apply would change in the current overlay; write nothing"
    ),
    confirm_danger: bool = typer.Option(
        False,
        "--confirm-danger",
        help="Required to apply changes touching the auth or server sections, or changing a raw-markup instance field (logo_svg, support, custom_scripts, ...)",
    ),
    confirm_connection_change: bool = typer.Option(
        False,
        "--confirm-connection-change",
        help="Required to repoint a data_source connection that already has registered tables",
    ),
    confirm_widen: bool = typer.Option(
        False,
        "--confirm-widen",
        help="Apply even when BigQuery tables would stop reading as each person and read as the service identity",
    ),
    acknowledge_subprocessor: bool = typer.Option(
        False,
        "--acknowledge-subprocessor",
        help=(
            "Apply even when ai.providers adds a named provider, or chat.llm.gateway a gateway host, the instance "
            "does not use yet (a new subprocessor)"
        ),
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit a machine-readable diff (--dry-run only)"),
) -> None:
    """Apply a YAML file to the server-config overlay.

    It goes through the same
    validated path as the admin UI: POST /api/admin/server-config.

    A partial file changes only what it names: a key left out of the file
    keeps its current value, and a key set to null is removed (a secret-named
    key is never sent, null included). --dry-run previews that merge on the
    exported overlay; a stored value the export leaves out shows as
    '<not exported>'.

    Section allowlisting, deep-merge, danger-zone confirmation, and audit
    logging all happen server-side exactly as they would for a form save —
    a section outside the editable allowlist is rejected, not silently
    written. This command additionally filters unknown sections and
    literal secret-shaped values out of the request BEFORE it is sent
    (client-side defense-in-depth; the server is still the final gate).
    """
    resolved = file.expanduser().resolve()
    if not resolved.is_file():
        typer.echo(f"Error: {file} is not a file", err=True)
        raise typer.Exit(1)
    try:
        raw = yaml.safe_load(read_user_text(resolved))
    except yaml.YAMLError as e:
        typer.echo(f"Error: {file} is not valid YAML: {e}", err=True)
        raise typer.Exit(1) from e
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        typer.echo(
            f"Error: {file} must contain a mapping of section -> config, got {type(raw).__name__}",
            err=True,
        )
        raise typer.Exit(1)
    for section, patch in raw.items():
        if not isinstance(patch, dict):
            typer.echo(f"Error: section '{section}' must be a mapping, got {type(patch).__name__}", err=True)
            raise typer.Exit(1)

    meta_resp = api_get("/api/admin/server-config")
    if meta_resp.status_code != 200:
        _fail(meta_resp)
    meta = meta_resp.json()
    editable_sections = set(meta.get("editable_sections", []))
    secret_patterns = [p.lower() for p in meta.get("secret_key_patterns", [])]
    danger_sections = set(meta.get("danger_sections", []))
    # Field-level companion to danger_sections — a handful of leaves (e.g.
    # instance.logo_svg) cost a confirmation on their own without dragging
    # their whole (mostly harmless) section into the danger zone. Server is
    # still the actual gate (a missing --confirm-danger 400s regardless of
    # what this prints); this is purely so `apply`'s own summary names what
    # actually tripped it, the same way it does for a whole danger section.
    danger_field_paths = {
        f"{section}.{field}" for section, fields in meta.get("danger_fields", {}).items() for field in fields
    }

    unknown_sections = sorted(set(raw.keys()) - editable_sections)
    if unknown_sections:
        typer.echo(
            f"Ignoring non-editable section(s): {', '.join(unknown_sections)} "
            f"(editable: {', '.join(sorted(editable_sections))})",
            err=True,
        )

    warned: list[str] = []
    sections: dict[str, Any] = {}
    for section, patch in raw.items():
        if section in unknown_sections:
            continue
        sections[section] = _scrub_secrets(patch, secret_patterns, warned)

    if warned:
        typer.echo(
            f"Stripped {len(warned)} secret-shaped literal value(s) before applying "
            f"(config apply never sends real secrets): {', '.join(warned)}",
            err=True,
        )

    overlay_resp = api_get("/api/admin/server-config/overlay")
    if overlay_resp.status_code != 200:
        _fail(overlay_resp)
    overlay_body = overlay_resp.json()
    retired_keys = overlay_body.get("retired_keys", [])
    current_overlay = _with_unexported(
        overlay_body.get("sections", {}),
        [*overlay_body.get("omitted_keys", []), *overlay_body.get("hidden_retired_keys", [])],
    )
    for dotted in [*overlay_body.get("hidden_unknown_keys", []), *overlay_body.get("hidden_invalid_keys", [])]:
        section, _, key = dotted.partition(".")
        section_overlay = current_overlay.setdefault(section, {})
        if isinstance(section_overlay, dict):
            section_overlay.setdefault(key, _NOT_EXPORTED)

    skipped = _drop_retired_keys(sections, retired_keys)
    if skipped:
        typer.echo(
            f"Skipping retired key(s) the server ignores: {', '.join(skipped)} (set them to null to remove a leftover value).",
            err=True,
        )
    sections = {section: patch for section, patch in sections.items() if patch}

    if not sections:
        if skipped and not unknown_sections and not warned:
            typer.echo("Nothing to apply: the file holds only retired keys.", err=True)
            if dry_run and as_json:
                typer.echo("[]")
            raise typer.Exit(0)
        typer.echo("Nothing to apply (no editable sections left after filtering).", err=True)
        raise typer.Exit(1)

    diff_current = {section: current_overlay.get(section, {}) for section in sections}
    merged = deep_merge(diff_current, sections)
    diff_rows = _diff(diff_current, {section: merged.get(section, {}) for section in sections})

    if dry_run:
        if as_json:
            typer.echo(json.dumps(diff_rows, indent=2, sort_keys=True, default=str))
        elif not diff_rows:
            typer.echo("No changes.")
        else:
            for row in diff_rows:
                typer.echo(f"{row['path']}: {row['before']!r} -> {row['after']!r}")
        return

    touched_danger = sorted(set(sections.keys()) & danger_sections)
    touched_danger_fields = sorted(row["path"] for row in diff_rows if row["path"] in danger_field_paths)
    payload: dict[str, Any] = {
        "sections": sections,
        "confirm_danger": confirm_danger,
        "confirm_connection_change": confirm_connection_change,
        "confirm_widen": confirm_widen,
        "acknowledge_subprocessor": acknowledge_subprocessor,
    }
    resp = api_post("/api/admin/server-config", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    # The server says which gated leaves it treated as changed: clearing a leaf or resending the stored value is
    # not one, which this command's own diff cannot tell. An older server does not say; the diff is the fallback.
    if isinstance(body.get("danger_fields"), list):
        touched_danger_fields = sorted(str(path) for path in body["danger_fields"])
    typer.echo(f"Applied {len(sections)} section(s): {', '.join(sorted(sections))}")
    if touched_danger:
        typer.echo(f"Danger-zone section(s) touched: {', '.join(touched_danger)}")
    if touched_danger_fields:
        typer.echo(f"Danger-zone field(s) touched: {', '.join(touched_danger_fields)}")
    if body.get("restart_required"):
        typer.echo("Restart required for at least one section to take effect.")
    for warning in body.get("warnings") or []:
        typer.echo(str(warning))
