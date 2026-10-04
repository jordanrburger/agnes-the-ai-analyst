import re

from fastapi.responses import JSONResponse
from packaging.version import InvalidVersion, Version
from starlette.requests import Request

from app.api.cli_artifacts import _find_wheel
from app.instance_config import get_value

FIRST_SELF_UPGRADING_CLI = Version("1.0.0")
ERROR_CODE = "cli_cannot_self_upgrade"
DOCS_PATH = "/documentation/troubleshooting#the-cli-is-too-old-to-upgrade-itself"

_USER_AGENT_RE = re.compile(r"^agnes/(?P<version>\S+)(?:\s+\((?P<os>[^)]*)\))?")


def legacy_cli(user_agent: str) -> tuple[str, str] | None:
    match = _USER_AGENT_RE.match(user_agent or "")
    if not match:
        return None
    raw = match.group("version")
    try:
        version = Version(raw)
    except InvalidVersion:
        return None
    if version >= FIRST_SELF_UPGRADING_CLI:
        return None
    return raw, (match.group("os") or "").strip().lower()


def _base_url(request: Request) -> str:
    try:
        configured = str(get_value("server", "public_url", default="") or "").strip()
    except Exception:  # noqa: BLE001
        configured = ""
    return configured.rstrip("/") or str(request.base_url).rstrip("/")


def _repair_command(base_url: str, os_name: str) -> str | None:
    if os_name != "windows":
        return f"curl -fsSL {base_url}/cli/install.sh | bash"
    wheel = _find_wheel()
    if wheel is None:
        return None
    return f"uv tool install --force {base_url}/cli/wheel/{wheel.name}"


def upgrade_required_message(version: str, os_name: str, base_url: str) -> str:
    lines = [
        (
            f"agnes {version} can no longer upgrade itself: `agnes self-upgrade` and "
            "`agnes update` report it as current although it is not, so this server no "
            "longer accepts it."
        ),
    ]
    command = _repair_command(base_url, os_name)
    if command:
        lines += [
            "Reinstall the CLI once; your sign-in and settings are kept:",
            f"  {command}",
        ]
    lines.append(f"Details: {base_url}{DOCS_PATH}")
    return "\n".join(lines)


def upgrade_required_response(request: Request) -> JSONResponse | None:
    found = legacy_cli(request.headers.get("user-agent", ""))
    if found is None:
        return None
    version, os_name = found
    return JSONResponse(
        status_code=426,
        content={
            "detail": upgrade_required_message(version, os_name, _base_url(request)),
            "error": ERROR_CODE,
            "cli_version": version,
            "min_cli_version": str(FIRST_SELF_UPGRADING_CLI),
        },
    )
