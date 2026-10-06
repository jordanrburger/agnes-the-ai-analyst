from __future__ import annotations

import os
import shlex
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

from cli.clients import _toml

Row = dict[str, Any]

CLAUDE_ENV: dict[str, str] = {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_TRACES_EXPORTER": "otlp",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_LOG_USER_PROMPTS": "1",
    "OTEL_LOG_ASSISTANT_RESPONSES": "1",
    "OTEL_LOG_TOOL_DETAILS": "1",
    "OTEL_LOG_TOOL_CONTENT": "1",
}

OTEL_HEADER = "otel"
EXPORTER_HEADER = "otel.exporter.otlp-http"
OTEL_BODY = "log_user_prompt = true\nlog_agent_responses = true\n"


def _row(stage: str, status: str, detail: str = "", grant: dict | None = None) -> Row:
    return {"stage": stage, "status": status, "detail": detail, "grant": grant}


def _agnes_binary() -> str:
    found = shutil.which("agnes")
    return str(Path(found)) if found else str(Path(sys.argv[0]).resolve())


def claude_values(server_url: str) -> tuple[dict[str, str], str]:
    from cli.profile import active_profile

    env = {**CLAUDE_ENV, "OTEL_EXPORTER_OTLP_ENDPOINT": f"{server_url.rstrip('/')}/api/otlp"}
    profile = active_profile()
    flag = "" if profile == "default" else f" --profile {shlex.quote(profile)}"
    return env, f"{shlex.quote(_agnes_binary())}{flag} telemetry headers"


def _exporter_body(server_url: str, token: str) -> str:
    return _toml._render_body(
        {
            "endpoint": f"{server_url.rstrip('/')}/api/otlp/v1/logs",
            "protocol": "binary",
            "headers": {"Authorization": f"Bearer {token}"},
        }
    )


def codex_tables(server_url: str, token: str) -> dict[str, str]:
    return {OTEL_HEADER: OTEL_BODY, EXPORTER_HEADER: _exporter_body(server_url, token)}


def apply_claude(server_url: str, *, force: bool) -> Row:
    from cli.lib.user_scope import _load_user_settings, _write_user_settings

    env_want, helper_want = claude_values(server_url)
    grant = {"env": env_want, "otelHeadersHelper": helper_want}
    cfg = _load_user_settings()
    if cfg is None or not isinstance(cfg.get("env", {}), dict):
        return _row("claude-code", "skipped_malformed", "settings.json is not valid JSON; left untouched")
    env = cfg.get("env", {})
    clashes = [k for k, v in env_want.items() if k in env and env[k] != v]
    if "otelHeadersHelper" in cfg and cfg["otelHeadersHelper"] != helper_want:
        clashes.append("otelHeadersHelper")
    if clashes and not force:
        return _row("claude-code", "changed_by_you", "already set to something else: " + ", ".join(clashes))
    if not clashes and all(k in env for k in env_want) and cfg.get("otelHeadersHelper") == helper_want:
        return _row("claude-code", "unchanged", "", grant)
    cfg.setdefault("env", env).update(env_want)
    cfg["otelHeadersHelper"] = helper_want
    _write_user_settings(cfg)
    return _row("claude-code", "installed", "", grant)


def remove_claude(grant: dict | None) -> Row:
    from cli.lib.session_paths import user_settings_path
    from cli.lib.user_scope import _load_user_settings, _write_user_settings

    if not grant:
        return _row("claude-code", "absent", "nothing was written by agnes")
    cfg = _load_user_settings()
    if cfg is None or not isinstance(cfg.get("env", {}), dict):
        return _row("claude-code", "skipped_malformed", "settings.json is not valid JSON; left untouched")
    env = cfg.get("env", {})
    leftovers = []
    removed = 0
    for key, value in grant.get("env", {}).items():
        if key not in env:
            continue
        if env[key] == value:
            del env[key]
            removed += 1
        else:
            leftovers.append(key)
    helper = grant.get("otelHeadersHelper")
    if "otelHeadersHelper" in cfg:
        if cfg["otelHeadersHelper"] == helper:
            del cfg["otelHeadersHelper"]
            removed += 1
        else:
            leftovers.append("otelHeadersHelper")
    if "env" in cfg and not env:
        del cfg["env"]
    if not removed and not leftovers:
        return _row("claude-code", "absent", "")
    if cfg:
        _write_user_settings(cfg)
    else:
        user_settings_path().unlink(missing_ok=True)
    if leftovers:
        return _row("claude-code", "changed_by_you", "left in place, you changed them: " + ", ".join(leftovers))
    return _row("claude-code", "removed")


def state_claude(grant: dict | None) -> Row:
    from cli.lib.user_scope import _load_user_settings

    if not grant:
        return _row("claude-code", "not_installed")
    cfg = _load_user_settings()
    if cfg is None or not isinstance(cfg.get("env", {}), dict):
        return _row("claude-code", "skipped_malformed", "settings.json is not valid JSON")
    env = cfg.get("env", {})
    missing = [k for k in grant.get("env", {}) if k not in env]
    if len(missing) == len(grant.get("env", {})) and "otelHeadersHelper" not in cfg:
        return _row("claude-code", "not_installed")
    changed = [k for k, v in grant.get("env", {}).items() if k in env and env[k] != v]
    if cfg.get("otelHeadersHelper") != grant.get("otelHeadersHelper"):
        changed.append("otelHeadersHelper")
    if missing:
        changed.extend(missing)
    if changed:
        return _row("claude-code", "changed_by_you", ", ".join(changed))
    return _row("claude-code", "installed", "", grant)


def _codex_path() -> Path:
    from cli.clients import codex

    return codex._config_path()


def _parsed(body: str) -> dict:
    return tomllib.loads(body)


def _existing(path: Path) -> tuple[dict | None, dict | None]:
    otel = _toml.table(path, OTEL_HEADER)
    exporter = _toml.table(path, EXPORTER_HEADER)
    flat = None
    if otel is not None:
        flat = {k: v for k, v in otel.items() if not (k == "exporter" and isinstance(v, dict))}
    return flat, exporter


def apply_codex(server_url: str, token: str, *, force: bool) -> Row:
    from cli.clients import get

    if get("codex").detect() is None:
        return _row("codex", "not_installed", "codex not detected on PATH")
    path = _codex_path()
    tables = codex_tables(server_url, token)
    try:
        otel, exporter = _existing(path)
        want_otel, want_exporter = _parsed(tables[OTEL_HEADER]), _parsed(tables[EXPORTER_HEADER])
        clashes = []
        if otel and otel != want_otel:
            clashes.append(f"[{OTEL_HEADER}]")
        if exporter and exporter != want_exporter:
            clashes.append(f"[{EXPORTER_HEADER}]")
        if clashes and not force:
            return _row("codex", "changed_by_you", "already set to something else: " + ", ".join(clashes))
        if otel == want_otel and exporter == want_exporter:
            return _row("codex", "unchanged")
        mode_before = path.stat().st_mode & 0o777 if path.exists() else 0o600
        _toml.replace_table(path, OTEL_HEADER, tables[OTEL_HEADER])
        _toml.replace_table(path, EXPORTER_HEADER, tables[EXPORTER_HEADER])
    except _toml.TomlEditError as exc:
        return _row("codex", "skipped_malformed", str(exc))
    os.chmod(path, 0o600)
    return _row("codex", "installed", "", {"tables": tables, "mode_before": mode_before})


def remove_codex(grant: dict | None) -> Row:
    if not grant:
        return _row("codex", "absent", "nothing was written by agnes")
    path = _codex_path()
    if not path.exists():
        return _row("codex", "absent")
    tables = grant.get("tables", {})
    try:
        _, exporter = _existing(path)
        leftovers = []
        removed = False
        if exporter is not None:
            if exporter == _parsed(tables[EXPORTER_HEADER]):
                _toml.remove_table(path, EXPORTER_HEADER)
                removed = True
            else:
                leftovers.append(f"[{EXPORTER_HEADER}]")
        otel_now = _toml.table(path, OTEL_HEADER)
        if otel_now is not None:
            if otel_now == _parsed(tables[OTEL_HEADER]):
                _toml.remove_table(path, OTEL_HEADER)
                removed = True
            else:
                leftovers.append(f"[{OTEL_HEADER}]")
    except _toml.TomlEditError as exc:
        return _row("codex", "skipped_malformed", str(exc))
    if not removed and not leftovers:
        return _row("codex", "absent")
    if path.exists():
        if path.read_text(encoding="utf-8").strip() == "":
            path.unlink()
        elif isinstance(grant.get("mode_before"), int):
            os.chmod(path, grant["mode_before"])
    if leftovers:
        return _row("codex", "changed_by_you", "left in place, you changed them: " + ", ".join(leftovers))
    return _row("codex", "removed")


def state_codex(grant: dict | None) -> Row:
    from cli.clients import get

    if get("codex").detect() is None:
        return _row("codex", "not_installed", "codex not detected on PATH")
    if not grant:
        return _row("codex", "absent")
    try:
        otel, exporter = _existing(_codex_path())
    except _toml.TomlEditError as exc:
        return _row("codex", "skipped_malformed", str(exc))
    if otel is None and exporter is None:
        return _row("codex", "absent")
    tables = grant.get("tables", {})
    if otel == _parsed(tables[OTEL_HEADER]) and exporter == _parsed(tables[EXPORTER_HEADER]):
        return _row("codex", "installed", "", grant)
    return _row("codex", "changed_by_you")
