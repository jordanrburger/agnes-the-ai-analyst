from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import httpx


class CliUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class CliInstall:
    bin: Path
    version: str


def install_cli(base_url: str, tool_root: Path) -> CliInstall:
    try:
        latest = httpx.get(f"{base_url}/cli/latest", timeout=30).json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CliUnavailable(f"{base_url}/cli/latest unreadable: {exc}") from exc
    name, version = latest.get("wheel_filename"), latest.get("version")
    if not name or not version:
        raise CliUnavailable(f"{base_url}/cli/latest names no wheel")
    uv = shutil.which("uv")
    if not uv:
        raise CliUnavailable("uv is not on PATH; it installs the CLI the instance serves")
    tool_root.mkdir(parents=True, exist_ok=True)
    wheel = tool_root / name
    with httpx.stream("GET", f"{base_url}/cli/wheel/{name}", timeout=180) as resp:
        if resp.status_code != 200:
            raise CliUnavailable(f"{base_url}/cli/wheel/{name} -> {resp.status_code}")
        with wheel.open("wb") as fh:
            for chunk in resp.iter_bytes():
                fh.write(chunk)
    env = {
        "HOME": str(tool_root),
        "UV_TOOL_DIR": str(tool_root / "tools"),
        "UV_TOOL_BIN_DIR": str(tool_root / "bin"),
        "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR") or str(Path.home() / ".cache" / "uv"),
        "PATH": os.pathsep.join([str(Path(uv).parent), "/usr/bin", "/bin"]),
    }
    done = subprocess.run(
        [uv, "tool", "install", "--force", str(wheel)], env=env, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise CliUnavailable(f"uv tool install {name} failed: {done.stderr[-500:]}")
    return CliInstall(bin=tool_root / "bin" / "agnes", version=version)
