from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

SCRUBBED_PREFIXES = ("CLAUDE", "ANTHROPIC")
_PASSED_THROUGH = ("LANG", "TERM", "TMPDIR", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")


def isolated_env(root: Path, *, extra_path: list[Path]) -> dict[str, str]:
    home = root / "home"
    for sub in (home / ".codex", home / ".config" / "agnes"):
        sub.mkdir(parents=True, exist_ok=True)
    tool_dirs = [str(Path(found).parent) for found in (shutil.which(t) for t in ("node", "git", "uv")) if found]
    path = [str(p) for p in extra_path] + tool_dirs + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    env = {k: os.environ[k] for k in _PASSED_THROUGH if k in os.environ}
    env.update(
        {
            "HOME": str(home),
            "CODEX_HOME": str(home / ".codex"),
            "AGNES_CONFIG_DIR": str(home / ".config" / "agnes"),
            "PATH": os.pathsep.join(dict.fromkeys(path)),
            "TERM": env.get("TERM", "dumb"),
            "LANG": env.get("LANG", "en_US.UTF-8"),
        }
    )
    return {k: v for k, v in env.items() if not k.startswith(SCRUBBED_PREFIXES)}


def write_logging_launcher(target: Path, real: Path, log: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    recorder = (
        "import json, subprocess, sys, time\n"
        "parent = subprocess.run(['ps', '-o', 'command=', '-p', sys.argv[2]], capture_output=True, text=True)"
        ".stdout.strip()[:300]\n"
        "row = {'ts': time.time(), 'pid': int(sys.argv[3]), 'parent': parent, 'args': sys.argv[4:]}\n"
        "with open(sys.argv[1], 'a') as fh:\n"
        "    fh.write(json.dumps(row) + '\\n')\n"
    )
    script = f'#!/bin/sh\n/usr/bin/python3 -c {_sh(recorder)} {_sh(str(log))} "$PPID" "$$" "$@"\nexec {_sh(str(real))} "$@"\n'
    target.write_text(script)
    target.chmod(0o755)


def _sh(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def read_invocations(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
