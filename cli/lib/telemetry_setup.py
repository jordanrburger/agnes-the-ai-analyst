from __future__ import annotations

import os
import re
import shlex
import sys
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit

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
    "OTEL_EXPORTER_OTLP_TIMEOUT": "25000",
    "CLAUDE_CODE_OTEL_SHUTDOWN_TIMEOUT_MS": "10000",
}

OTEL_HEADER = "otel"
EXPORTER_HEADER = "otel.exporter.otlp-http"
OTEL_BODY = "log_user_prompt = true\nlog_agent_responses = true\n"
TOKEN_PLACEHOLDER = "<telemetry-token>"
DEFAULT_PORTS = {"http": 80, "https": 443}


def _row(stage: str, status: str, detail: str = "", grant: dict | None = None) -> Row:
    return {"stage": stage, "status": status, "detail": detail, "grant": grant}


def claude_values(server_url: str) -> tuple[dict[str, str], str]:
    env = {**CLAUDE_ENV, "OTEL_EXPORTER_OTLP_ENDPOINT": f"{server_url.rstrip('/')}/api/otlp"}
    return env, _claude_helper()


def _claude_helper() -> str:
    from cli.lib.telemetry_token import helper_path

    return _helper_command(str(helper_path()))


def _helper_command(path: str) -> str:
    if sys.platform != "win32":
        return shlex.quote(path)
    return path if re.fullmatch(r"[A-Za-z0-9_.:\\-]+", path) else f'"{path}"'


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


def grant_tables(server_url: str) -> dict[str, str]:
    return codex_tables(server_url, TOKEN_PLACEHOLDER)


def _map_authorization(parsed: dict, convert) -> dict:
    headers = parsed.get("headers")
    if not isinstance(headers, dict) or not isinstance(headers.get("Authorization"), str):
        return parsed
    return {**parsed, "headers": {**headers, "Authorization": convert(headers["Authorization"])}}


def _same_exporter(existing: dict | None, template_body: str, token: str | None) -> bool:
    if existing is None or token is None:
        return False
    expected = _parsed(template_body)

    def fill(value: str) -> str:
        return value.replace(TOKEN_PLACEHOLDER, token)

    return existing == _map_authorization(expected, fill)


def _claude_state() -> tuple[dict | None, str]:
    from cli.lib.user_scope import _load_user_settings

    cfg = _load_user_settings()
    if cfg is None:
        return None, "settings.json is not valid JSON; left untouched"
    if not isinstance(cfg.get("env", {}), dict):
        return None, "settings.json has an env that is not an object; left untouched"
    return cfg, ""


def apply_claude(server_url: str, *, force: bool, previous: dict | None = None) -> Row:
    from cli.lib.session_paths import user_settings_path
    from cli.lib.user_scope import _write_user_settings

    env_want, helper_want = claude_values(server_url)
    cfg, problem = _claude_state()
    if cfg is None:
        return _row("claude-code", "skipped_malformed", problem)
    prev_env = (previous or {}).get("env", {})
    prev_helper = (previous or {}).get("otelHeadersHelper")
    env = cfg.get("env", {})
    clashes = [
        k for k, v in env_want.items() if k in env and env[k] != v and not (k in prev_env and env[k] == prev_env[k])
    ]
    current_helper = cfg.get("otelHeadersHelper")
    if current_helper is not None and current_helper != helper_want and current_helper != prev_helper:
        clashes.append("otelHeadersHelper")
    if clashes and not force:
        return _row("claude-code", "changed_by_you", "already set to something else: " + ", ".join(clashes))
    ours_env = {k: v for k, v in env_want.items() if k not in env or env[k] != v or k in prev_env}
    ours_helper = helper_want if current_helper != helper_want or prev_helper is not None else None
    grant = {
        "env": ours_env,
        "otelHeadersHelper": ours_helper,
        "env_created": previous["env_created"] if previous else "env" not in cfg,
        "file_created": previous["file_created"] if previous else not user_settings_path().exists(),
    }
    if all(k in env and env[k] == v for k, v in env_want.items()) and current_helper == helper_want:
        return _row("claude-code", "unchanged", "", previous or grant)
    cfg.setdefault("env", env).update(env_want)
    cfg["otelHeadersHelper"] = helper_want
    _write_user_settings(cfg)
    return _row("claude-code", "installed", "", grant)


def _host(parts: SplitResult) -> str | None:
    netloc = parts.netloc
    host = netloc[: netloc.find("]") + 1] if netloc.startswith("[") else netloc.partition(":")[0]
    return "".join(c.lower() if c.isascii() else c for c in host) or None


def _within(value: object, endpoint: str) -> bool:
    if not isinstance(value, str) or any(ord(c) <= 32 or ord(c) == 127 or c in "\\@" for c in value):
        return False
    try:
        want, got = urlsplit(endpoint), urlsplit(value)
        want_port = want.port or DEFAULT_PORTS.get(want.scheme)
        got_port = got.port or DEFAULT_PORTS.get(got.scheme)
    except ValueError:
        return False
    host = _host(got)
    if got.scheme != want.scheme or host is None or host != _host(want) or got_port != want_port:
        return False
    if got.query or got.fragment or not (got.path == want.path or got.path.startswith(want.path + "/")):
        return False
    rest = got.path[len(want.path) :]
    return rest.isascii() and "%" not in rest and "//" not in rest and not {".", ".."} & set(rest.split("/"))


def _endpoints_elsewhere(env: dict, endpoint: str) -> list[str]:
    elsewhere = [
        key
        for key, value in env.items()
        if key.startswith("OTEL_EXPORTER_OTLP_") and key.endswith("ENDPOINT") and not _within(value, endpoint)
    ]
    if "OTEL_EXPORTER_OTLP_ENDPOINT" not in env:
        elsewhere.insert(0, "OTEL_EXPORTER_OTLP_ENDPOINT")
    return elsewhere


def publish_claude_header(server_url: str) -> str:
    from cli.lib import telemetry_token

    endpoint = claude_values(server_url)[0]["OTEL_EXPORTER_OTLP_ENDPOINT"]
    cfg, problem = _claude_state()
    elsewhere = _endpoints_elsewhere(cfg.get("env", {}), endpoint) if cfg is not None else []
    if cfg is not None and not elsewhere:
        telemetry_token.write_header(server_url)
        return ""
    telemetry_token.headers_path().unlink(missing_ok=True)
    if not elsewhere:
        return f"the telemetry token is withheld: {problem}"
    return f"the telemetry token is withheld while {', '.join(elsewhere)} does not point at {endpoint}"


def install_claude(server_url: str, *, force: bool, previous: dict | None = None) -> Row:
    from cli.lib import telemetry_token

    telemetry_token.write_script()
    row = apply_claude(server_url, force=force, previous=previous)
    withheld = publish_claude_header(server_url)
    if not withheld or row["status"] == "skipped_malformed":
        return row
    status = "changed_by_you" if row["status"] in ("installed", "unchanged") else row["status"]
    return {**row, "status": status, "detail": "; ".join(part for part in (row["detail"], withheld) if part)}


def remove_claude(grant: dict | None) -> Row:
    from cli.lib.session_paths import user_settings_path
    from cli.lib.user_scope import _write_user_settings

    if not grant:
        return _row("claude-code", "absent", "nothing was written by agnes")
    cfg, problem = _claude_state()
    if cfg is None:
        return _row("claude-code", "skipped_malformed", problem)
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
    if helper is not None and "otelHeadersHelper" in cfg:
        if cfg["otelHeadersHelper"] == helper:
            del cfg["otelHeadersHelper"]
            removed += 1
        else:
            leftovers.append("otelHeadersHelper")
    if "env" in cfg and not env and grant.get("env_created"):
        del cfg["env"]
    if not removed and not leftovers:
        return _row("claude-code", "absent", "")
    if not cfg and grant.get("file_created"):
        user_settings_path().unlink(missing_ok=True)
    else:
        _write_user_settings(cfg)
    if leftovers:
        return _row("claude-code", "changed_by_you", "left in place, you changed them: " + ", ".join(leftovers))
    return _row("claude-code", "removed")


def state_claude(grant: dict | None) -> Row:
    from cli.lib import telemetry_token

    if not grant:
        return _row("claude-code", "absent")
    cfg, problem = _claude_state()
    if cfg is None:
        return _row("claude-code", "skipped_malformed", problem)
    env = cfg.get("env", {})
    want_env = grant.get("env", {})
    helper = grant.get("otelHeadersHelper")
    missing = [k for k in want_env if k not in env]
    helper_missing = helper is not None and "otelHeadersHelper" not in cfg
    if (want_env or helper is not None) and len(missing) == len(want_env) and (helper is None or helper_missing):
        return _row("claude-code", "missing")
    changed = [k for k, v in want_env.items() if k in env and env[k] != v] + missing
    if helper is not None and (helper_missing or cfg["otelHeadersHelper"] != helper):
        changed.append("otelHeadersHelper")
    if changed:
        return _row("claude-code", "changed_by_you", ", ".join(changed))
    if cfg.get("otelHeadersHelper") == _claude_helper() and not telemetry_token.header_ready():
        return _row(
            "claude-code",
            "no_token",
            f"the helper refuses: {telemetry_token.HEADERS_FILE} or the script that prints it is missing, "
            "unreadable or not executable; run `agnes telemetry enable`",
            grant,
        )
    return _row("claude-code", "installed", "", grant)


def _codex_path() -> Path:
    from cli.clients import codex

    return codex._config_path()


def _parsed(body: str) -> dict:
    return tomllib.loads(body)


def _existing(path: Path) -> tuple[dict | None, dict | None, list[str]]:
    otel = _toml.table(path, OTEL_HEADER)
    flat = None
    foreign: list[str] = []
    if otel is not None:
        flat = {k: v for k, v in otel.items() if not (k == "exporter" and isinstance(v, dict))}
        exporters = otel.get("exporter")
        if isinstance(exporters, dict):
            foreign = [f"[otel.exporter.{k}]" for k in exporters if k != "otlp-http"]
    return flat, _toml.table(path, EXPORTER_HEADER), foreign


def codex_installed() -> bool:
    from cli.clients import get

    return get("codex").detect() is not None


def apply_codex(
    server_url: str, token: str, *, force: bool, previous: dict | None = None, previous_token: str | None = None
) -> Row:
    if not codex_installed():
        return _row("codex", "not_installed", "codex not found on PATH or in the ChatGPT app")
    path = _codex_path()
    tables = codex_tables(server_url, token)
    try:
        otel, exporter, foreign = _existing(path)
        want_otel, want_exporter = _parsed(tables[OTEL_HEADER]), _parsed(tables[EXPORTER_HEADER])
        prev_tables = (previous or {}).get("tables", {})
        prev_otel = _parsed(prev_tables[OTEL_HEADER]) if OTEL_HEADER in prev_tables else None
        prev_exporter_owned = EXPORTER_HEADER in prev_tables and _same_exporter(
            exporter, prev_tables[EXPORTER_HEADER], previous_token
        )
        clashes = list(foreign)
        if otel and otel != want_otel and otel != prev_otel:
            clashes.append(f"[{OTEL_HEADER}]")
        if exporter and exporter != want_exporter and not prev_exporter_owned:
            clashes.append(f"[{EXPORTER_HEADER}]")
        if clashes and not force:
            return _row("codex", "changed_by_you", "already set to something else: " + ", ".join(clashes))
        existed = path.exists()
        current_mode = path.stat().st_mode & 0o777 if existed else 0o600
        mode_before = previous["mode_before"] if previous else current_mode
        grant = {"tables": grant_tables(server_url), "mode_before": mode_before}
        if otel == want_otel and exporter == want_exporter and not foreign:
            return _row("codex", "unchanged", "", grant)
        if existed:
            os.chmod(path, 0o600)
        _toml.replace_table(path, OTEL_HEADER, tables[OTEL_HEADER])
        _toml.replace_table(path, EXPORTER_HEADER, tables[EXPORTER_HEADER])
    except _toml.TomlEditError as exc:
        return _row("codex", "skipped_malformed", str(exc))
    os.chmod(path, 0o600)
    return _row("codex", "installed", "", grant)


def remove_codex(grant: dict | None, token: str | None = None) -> Row:
    if not grant:
        return _row("codex", "absent", "nothing was written by agnes")
    path = _codex_path()
    if not path.exists():
        return _row("codex", "absent")
    tables = grant.get("tables", {})
    try:
        _, exporter, _ = _existing(path)
        leftovers = []
        removed = False
        if exporter is not None:
            if _same_exporter(exporter, tables[EXPORTER_HEADER], token):
                _toml.remove_table(path, EXPORTER_HEADER)
                removed = True
            else:
                leftovers.append(f"[{EXPORTER_HEADER}]")
        otel_now, _, _ = _existing(path)
        if otel_now is not None:
            if otel_now == _parsed(tables[OTEL_HEADER]):
                _toml.remove_table(path, OTEL_HEADER, exact=True)
                removed = True
            else:
                leftovers.append(f"[{OTEL_HEADER}]")
    except _toml.TomlEditError as exc:
        return _row("codex", "skipped_malformed", str(exc))
    if not removed and not leftovers:
        return _row("codex", "absent")
    token_left = f"[{EXPORTER_HEADER}]" in leftovers
    unconfirmed = token_left and token is None
    if path.exists():
        if path.read_text(encoding="utf-8").strip() == "":
            path.unlink()
        elif token_left:
            os.chmod(path, 0o600)
        elif isinstance(grant.get("mode_before"), int):
            os.chmod(path, grant["mode_before"])
    if unconfirmed:
        others = [h for h in leftovers if h != f"[{EXPORTER_HEADER}]"]
        detail = f"cannot confirm the token; remove [{EXPORTER_HEADER}] by hand"
        if others:
            detail += "; left in place, you changed them: " + ", ".join(others)
        return _row("codex", "changed_by_you", detail)
    if leftovers:
        suffix = "; the file stays owner-only (0600) because it may still hold the token" if token_left else ""
        return _row("codex", "changed_by_you", "left in place, you changed them: " + ", ".join(leftovers) + suffix)
    return _row("codex", "removed")


def state_codex(grant: dict | None, token: str | None = None) -> Row:
    if not codex_installed():
        return _row("codex", "not_installed", "codex not found on PATH or in the ChatGPT app")
    if not grant:
        return _row("codex", "absent")
    try:
        otel, exporter, _ = _existing(_codex_path())
    except _toml.TomlEditError as exc:
        return _row("codex", "skipped_malformed", str(exc))
    if otel is None and exporter is None:
        return _row("codex", "missing")
    tables = grant.get("tables", {})
    if otel == _parsed(tables[OTEL_HEADER]) and _same_exporter(exporter, tables[EXPORTER_HEADER], token):
        return _row("codex", "installed", "", grant)
    return _row("codex", "changed_by_you")
