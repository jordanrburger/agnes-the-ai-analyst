"""CLI artifact download + install script endpoints (#9)."""

import os
import re
import shlex
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from cli.profile import profile_name_from_server

# Strict allowlists for values interpolated into the generated install.sh.
# The endpoint is unauthenticated and users `curl | bash` it, so any shell
# metacharacter leaking through the Host header or AGNES_VERSION env var
# would become RCE. `shlex.quote` is applied on top for defense in depth.
#
# Host charset allows underscores (Docker Compose hostnames) and `[` `]` `:`
# so IPv6 literals like http://[::1]:8000 pass. Optional trailing path lets
# reverse-proxy deployments (request.base_url = "https://host/agnes/") work.
#
# `\Z` (not `$`) anchors strictly to end-of-string. Python's `$` also matches
# immediately before a trailing `\n`, which would let a crafted Host header
# like "good.example.com\n$(rm -rf /)" slip past the allowlist. `\Z` closes
# that bypass — shlex.quote downstream is still defense-in-depth.
_SAFE_URL_RE = re.compile(r"^https?://[A-Za-z0-9._\-\[\]:]+(:\d+)?(/[A-Za-z0-9._\-/]*)?\Z")
# `+` is allowed because a CI-built wheel carries the build id as a PEP 440
# local segment (`0.101.0+2026.09.124`, see scripts/ci/stamp_build_version.py).
# Without it every real version failed this allowlist and the install script
# silently announced "dev" instead. The value is only ever echoed, and
# shlex.quote below is the actual injection defence.
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._+\-]+\Z")

router = APIRouter(tags=["cli"])


class _WheelResponse(FileResponse):
    chunk_size = 1024 * 1024


def _dist_dir() -> Path:
    return Path(os.environ.get("AGNES_CLI_DIST_DIR", "/app/dist"))


def _find_wheel() -> Path | None:
    d = _dist_dir()
    if not d.exists():
        return None
    wheels = sorted(d.glob("*.whl"))
    return wheels[-1] if wheels else None


@router.get("/cli/latest")
async def cli_latest():
    """Metadata for the currently-shipped CLI wheel.

    Consumed by `agnes` CLI's auto-update check so it can warn when a newer
    version is on the server. Public + cacheable — no secrets here.
    Returns `version=None` when the server has no wheel yet (dev image that
    didn't run `uv build`).
    """
    wheel = _find_wheel()
    if not wheel:
        return {"version": None, "wheel_filename": None, "download_url_path": None}
    # PEP 427 wheel filename: {name}-{version}(-{build})?-{py}-{abi}-{plat}.whl
    # The version is the second `-`-separated token.
    parts = wheel.stem.split("-")
    version = parts[1] if len(parts) >= 2 else None
    return {
        "version": version,
        "wheel_filename": wheel.name,
        "download_url_path": f"/cli/wheel/{wheel.name}",
    }


@router.get("/cli/download")
async def cli_download():
    wheel = _find_wheel()
    if not wheel:
        raise HTTPException(
            status_code=404,
            detail=(
                "CLI wheel not found in dist dir. Build it with `uv build --wheel` "
                "or run the official docker image (which builds on image-build)."
            ),
        )
    return _WheelResponse(
        path=str(wheel),
        filename=wheel.name,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{wheel.name}"'},
    )


@router.get("/cli/wheel/{wheel_name}")
async def cli_wheel_versioned(wheel_name: str):
    """Serve the currently-present wheel at a PEP 427-compliant URL.

    Only the exact filename of the current wheel is honoured; any other
    `wheel_name` returns 404. No filesystem lookup is done from user input —
    the path param is only compared against `_find_wheel().name`.
    """
    wheel = _find_wheel()
    if not wheel or wheel.name != wheel_name:
        raise HTTPException(status_code=404, detail="Wheel not found")
    return _WheelResponse(
        path=str(wheel),
        filename=wheel.name,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{wheel.name}"'},
    )


@router.get("/cli/install.sh", response_class=PlainTextResponse)
async def cli_install_script(request: Request):
    """Shell installer — bakes this server's URL into the generated config."""
    base_url = str(request.base_url).rstrip("/")
    if not _SAFE_URL_RE.match(base_url):
        raise HTTPException(status_code=400, detail="Unexpected server URL format")
    version = os.environ.get("AGNES_VERSION", "dev")
    if not _SAFE_VERSION_RE.match(version):
        version = "dev"
    # shlex.quote hardens against anything that slipped past the regex
    server_q = shlex.quote(base_url)
    version_q = shlex.quote(version)
    profile_name = profile_name_from_server(base_url) or "<name>"
    script = f"""#!/usr/bin/env bash
# Agnes CLI installer — server: {base_url}
set -euo pipefail

SERVER={server_q}
PROFILE="${{AGNES_PROFILE:-}}"
BASE_DIR="${{AGNES_CONFIG_DIR:-$HOME/.config/agnes}}"
if [ -z "$PROFILE" ] || [ "$PROFILE" = "default" ]; then
    CFG_DIR="$BASE_DIR"
    PROFILE_FLAG=""
elif printf '%s' "$PROFILE" | grep -Eq '^[a-z0-9][a-z0-9-]{{0,31}}$' && [ "$(printf '%s' "$PROFILE" | wc -l)" -eq 0 ]; then
    CFG_DIR="$BASE_DIR/profiles/$PROFILE"
    PROFILE_FLAG="--profile $PROFILE "
else
    echo "error: AGNES_PROFILE is not a valid CLI profile name (lowercase letters, digits and hyphens, 1-32 characters, starting with a letter or digit); nothing was installed" >&2
    exit 1
fi
echo "Installing Agnes CLI from $SERVER (version: {version_q})"

# 1. Download the wheel
# Portable mktemp: X's must be at the end of the template on both GNU and BSD/macOS.
TMPDIR_WHEEL=$(mktemp -d -t agnes_cli.XXXXXX)
trap 'rm -rf "$TMPDIR_WHEEL"' EXIT
# Use -OJ so curl honours Content-Disposition and saves the wheel with its real
# PEP-427 filename (pip / uv tool install reject filenames without a version).
# --max-redirs 0 because -OJ takes the saved filename from the response and -L
# follows redirects across hosts: a hostname alias answering 308 would have the
# redirect target's wheel installed with nothing on screen to say the download
# moved. Any redirect now aborts with
# `curl: (47) Maximum (0) redirects followed`.
(cd "$TMPDIR_WHEEL" && curl -fsSL --max-redirs 0 -OJ "$SERVER/cli/download")
WHEEL=$(ls "$TMPDIR_WHEEL"/*.whl 2>/dev/null | head -n1)
if [ -z "$WHEEL" ]; then
    echo "error: wheel download failed (no .whl found in $TMPDIR_WHEEL)" >&2
    exit 1
fi

# 2. Install via pip (prefer uv tool install if available)
case "$(uname -sm)" in
    "Darwin x86_64")
        export UV_NO_BUILD_PACKAGE=cryptography
        export PIP_ONLY_BINARY=cryptography
        ;;
esac
if command -v uv >/dev/null 2>&1; then
    case "$(uname -s)" in
        MINGW*|MSYS*|CYGWIN*)
            export UV_TOOL_DIR="$USERPROFILE\\.agnes\\uv\\tools"
            export UV_TOOL_BIN_DIR="$USERPROFILE\\.local\\bin"
            export UV_PYTHON_INSTALL_DIR="$USERPROFILE\\.agnes\\uv\\python"
            ;;
    esac
    uv tool install --force "$WHEEL"
else
    python3 -m pip install --user --force-reinstall "$WHEEL"
fi

# 3. Seed/merge the server URL in CLI config. MERGE (do not truncate) so a
#    re-run of this installer on an already-initialized machine preserves
#    workspace_root and any other keys — a naive `cat > config.yaml` would wipe
#    them. Done in shell so it never depends on `agnes` being on PATH yet.
mkdir -p "$CFG_DIR"
CFG="$CFG_DIR/config.yaml"
PROFILE_HINT="  curl -fsSL $SERVER/cli/install.sh | AGNES_PROFILE={profile_name} bash
  agnes --profile {profile_name} auth whoami   (or export AGNES_PROFILE={profile_name}; AGNES_CONFIG_DIR=<dir> for a separate config root)"

classify_config() {{
    "$1" - "$2" "$SERVER" <<'PYEOF'
import sys
sys.path[:] = [p for p in sys.path if p not in ("", ".")]
try:
    import yaml
except ImportError:
    sys.exit(3)
from urllib.parse import urlsplit


def verdict():
    try:
        with open(sys.argv[1], encoding="utf-8") as handle:
            source = handle.read()
        node = yaml.compose(source, Loader=yaml.SafeLoader)
        data = yaml.safe_load(source)
    except Exception:
        return "UNKNOWN"
    if any(is_marker(line) for line in source.splitlines()):
        return "UNKNOWN"
    if node is None:
        return "ABSENT"
    if not isinstance(node, yaml.MappingNode) or node.flow_style or not isinstance(data, dict):
        return "UNKNOWN"
    keys = [k.value for k, _ in node.value if isinstance(k, yaml.ScalarNode)]
    if keys.count("server") > 1:
        return "UNKNOWN"
    if "server" not in data:
        return "ABSENT"
    current = data["server"]
    if not isinstance(current, str) or not current.strip() or len(current.strip().splitlines()) != 1:
        return "UNKNOWN"
    if identity(current) == identity(sys.argv[2]):
        return "SAME"
    return "DIFFERENT " + current.strip()


def is_marker(line):
    return line.rstrip() in ("---", "...") or line.startswith(("--- ", "---\t", "... ", "...\t", "%"))


def identity(url):
    parts = urlsplit(url.strip())
    return (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query)


print(verdict())
PYEOF
}}

if [ -f "$CFG" ]; then
    CFG_STATE=UNKNOWN
    CFG_PY=""
    UV_PY=""
    if command -v uv >/dev/null 2>&1; then
        UV_TOOL_DIR=$(uv tool dir 2>/dev/null || true)
        if [ -n "$UV_TOOL_DIR" ]; then
            UV_PY="$UV_TOOL_DIR/agnes-the-ai-analyst/bin/python"
        fi
    fi
    for PY in "$UV_PY" python3; do
        if [ -z "$PY" ] || ! command -v "$PY" >/dev/null 2>&1; then
            continue
        fi
        if CFG_STATE=$(classify_config "$PY" "$CFG" 2>/dev/null); then
            CFG_PY="$PY"
            break
        fi
        CFG_STATE=UNKNOWN
    done
    case "$CFG_STATE" in
        "DIFFERENT "*)
            EXISTING="${{CFG_STATE#DIFFERENT }}"
            echo "Installed."
            echo "This CLI${{PROFILE:+ profile '$PROFILE'}} already points at $EXISTING; left it unchanged."
            echo "To use $SERVER as well, install it into a second profile:"
            echo "$PROFILE_HINT"
            exit 0
            ;;
        SAME)
            ;;
        ABSENT)
            CFG_TMP=$(mktemp "$CFG_DIR/config.yaml.XXXXXX")
            if ! cat "$CFG" > "$CFG_TMP" 2>/dev/null; then
                echo "error: could not read existing config $CFG; leaving it untouched" >&2
                rm -f "$CFG_TMP"
                exit 1
            fi
            if [ -s "$CFG_TMP" ] && [ -n "$(tail -c 1 "$CFG_TMP")" ]; then
                printf '\\n' >> "$CFG_TMP"
            fi
            printf 'server: %s\\n' "$SERVER" >> "$CFG_TMP"
            if [ "$(classify_config "$CFG_PY" "$CFG_TMP" 2>/dev/null)" != "SAME" ]; then
                rm -f "$CFG_TMP"
                echo "error: adding the server to $CFG would not leave a readable CLI config; left it untouched." >&2
                echo "Add 'server: $SERVER' to it by hand, or install $SERVER into a second profile:" >&2
                echo "$PROFILE_HINT" >&2
                exit 1
            fi
            mv "$CFG_TMP" "$CFG"
            ;;
        *)
            echo "error: could not read $CFG as a CLI config; left it untouched." >&2
            echo "Fix or remove that file and run this installer again, or install $SERVER into a second profile:" >&2
            echo "$PROFILE_HINT" >&2
            exit 1
            ;;
    esac
else
    printf 'server: %s\\n' "$SERVER" > "$CFG"
fi

echo "Installed."
echo "Next steps:"
echo "  1. Sign in to $SERVER and create a personal access token at $SERVER/settings/api"
echo "  2. Export it:   export AGNES_TOKEN=<your-token>"
echo "  3. Verify:      agnes ${{PROFILE_FLAG}}auth whoami"
"""
    return script
