from __future__ import annotations

import ntpath
import os
import sys
from collections.abc import Callable
from pathlib import Path

AGNES_UV_DIRS: dict[str, tuple[str, ...]] = {
    "UV_TOOL_DIR": (".agnes", "uv", "tools"),
    "UV_TOOL_BIN_DIR": (".local", "bin"),
    "UV_PYTHON_INSTALL_DIR": (".agnes", "uv", "python"),
}


def user_profile() -> str:
    return os.environ.get("USERPROFILE") or str(Path.home())


def agnes_uv_env(profile: str) -> dict[str, str]:
    return {name: ntpath.join(profile, *parts) for name, parts in AGNES_UV_DIRS.items()}


def path_is_within(child: str, parent: str) -> bool:
    if not child or not parent:
        return False
    c = ntpath.normcase(ntpath.normpath(child))
    p = ntpath.normcase(ntpath.normpath(parent))
    try:
        return ntpath.commonpath([c, p]) == p
    except ValueError:
        return False


def _package_parts(path: str, local_appdata: str) -> list[str] | None:
    if not path or not local_appdata:
        return None
    packages = ntpath.join(local_appdata, "Packages")
    if not path_is_within(path, packages):
        return None
    rel = ntpath.relpath(ntpath.normpath(path), ntpath.normpath(packages))
    parts = [part for part in rel.split("\\") if part]
    if len(parts) < 2 or parts[1].lower() != "localcache":
        return None
    return parts


def package_family(path: str, local_appdata: str) -> str | None:
    parts = _package_parts(path, local_appdata)
    return parts[0] if parts else None


def unredirected_path(path: str, *, local_appdata: str, appdata: str) -> str | None:
    if not appdata:
        return None
    parts = _package_parts(path, local_appdata)
    if parts is None or len(parts) < 3:
        return None
    target_root = {"roaming": appdata, "local": local_appdata}.get(parts[2].lower())
    if target_root is None:
        return None
    return ntpath.join(target_root, *parts[3:])


def container_only_family(
    prefix: str,
    base_prefix: str,
    *,
    local_appdata: str,
    realpath: Callable[[str], str] = os.path.realpath,
) -> str | None:
    candidates = [candidate for path in (prefix, base_prefix) if path for candidate in (path, realpath(path))]
    for candidate in candidates:
        family = package_family(candidate, local_appdata)
        if family:
            return family
    return None


def _powershell_profile_path(parts: tuple[str, ...]) -> str:
    return ntpath.join("$env:USERPROFILE", *parts)


def repair_command(server_url: str) -> str:
    env = "; ".join(f'$env:{name} = "{_powershell_profile_path(parts)}"' for name, parts in AGNES_UV_DIRS.items())
    return (
        '$d = Join-Path $env:TEMP ("agnes-cli-" + [guid]::NewGuid()); New-Item -ItemType Directory $d | Out-Null; '
        f"Push-Location $d; curl.exe -fsSL --max-redirs 0 -OJ {server_url.rstrip('/')}/cli/download; Pop-Location; "
        f"{env}; uv tool install --force (Get-ChildItem $d -Filter *.whl)[0].FullName"
    )


def install_problem(server_url: str) -> str | None:
    if sys.platform != "win32":
        return None
    family = container_only_family(sys.prefix, sys.base_prefix, local_appdata=os.environ.get("LOCALAPPDATA", ""))
    if family is None:
        return None
    return (
        f"agnes is installed inside the private folder of the Windows app package {family}: Windows "
        "redirected everything written under AppData while setup ran inside that app (the Claude desktop "
        "app is one), so `agnes` and the Claude Code telemetry helper only work inside it. It moves itself "
        "to %USERPROFILE%\\.agnes at the next Claude Code session start in that app, or now with "
        "`agnes self-upgrade` run inside it. If that keeps failing, close the app and reinstall from a normal "
        f"PowerShell window: {repair_command(server_url)}"
    )
