import re
import shlex
from ipaddress import ip_address
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse
from packaging.version import InvalidVersion, Version
from starlette.requests import Request

from app.instance_config import get_public_url

FIRST_SELF_UPGRADING_CLI = Version("1.0.0")
ERROR_CODE = "cli_cannot_self_upgrade"
DISTRIBUTION = "agnes-the-ai-analyst"
DOCS_PATH = "/documentation/troubleshooting#the-cli-is-too-old-to-upgrade-itself"
GUIDED_SETUP_PATH = "/how-it-works#cli"

_USER_AGENT_RE = re.compile(r"^agnes/(?P<version>\S+)(?:\s+\((?P<os>[^)]*)\))?")
_SAFE_BASE_URL_RE = re.compile(r"^https?://[A-Za-z0-9._\-\[\]:]+(/[A-Za-z0-9._\-/]*)?\Z")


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


def safe_base_url(candidate: str) -> str | None:
    base = (candidate or "").strip().rstrip("/")
    if not _SAFE_BASE_URL_RE.match(base):
        return None
    try:
        has_host = bool(urlsplit(base).hostname)
    except ValueError:
        return None
    return base if has_host else None


def _is_loopback(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _base_url(request: Request) -> str | None:
    try:
        configured = safe_base_url(get_public_url())
    except Exception:  # noqa: BLE001
        configured = None
    from_request = safe_base_url(str(request.base_url))
    if configured and _is_loopback(configured) and from_request and not _is_loopback(from_request):
        return from_request
    return configured or from_request


def upgrade_required_message(version: str, os_name: str, base_url: str | None) -> str:
    origin = base_url or ""
    lines = [
        (
            f"agnes {version} can no longer upgrade itself: `agnes self-upgrade` and "
            "`agnes update` report it as current although it is not, so this server no "
            "longer accepts it. Reinstall the CLI once; your sign-in and settings are kept."
        ),
    ]
    if base_url and os_name != "windows":
        lines.append(f"  curl -fsSL {shlex.quote(base_url + '/cli/install.sh')} | bash")
    elif os_name == "windows":
        lines.append(f"On Windows, repeat the CLI step of the guided setup: {origin}{GUIDED_SETUP_PATH}")
    lines += [
        (
            f"If `agnes --version` still shows {version} afterwards, an older copy installed "
            f"with pip or pipx comes first on your PATH: remove it with `pipx uninstall {DISTRIBUTION}` "
            f"or `pip uninstall {DISTRIBUTION}`."
        ),
        f"Details: {origin}{DOCS_PATH}",
    ]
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
