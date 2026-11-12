from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO = Path(__file__).resolve().parent.parent


def _closure(requirements: list[str]) -> set[str]:
    seen: set[tuple[str, str]] = set()
    stack = [(canonicalize_name(r.name), extra) for r in map(Requirement, requirements) for extra in ("", *r.extras)]
    while stack:
        name, extra = stack.pop()
        if (name, extra) in seen:
            continue
        seen.add((name, extra))
        try:
            required = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue
        for line in required:
            req = Requirement(line)
            if req.marker is not None and not req.marker.evaluate({"extra": extra}):
                continue
            stack.extend((canonicalize_name(req.name), e) for e in ("", *req.extras))
    return {name for name, _ in seen}


def server_only_distributions() -> set[str]:
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return _closure(project["optional-dependencies"]["server"]) - _closure(project["dependencies"])


def server_only_modules() -> list[str]:
    server_only = server_only_distributions()
    modules = [
        module
        for module, dists in metadata.packages_distributions().items()
        if dists and all(canonicalize_name(d) in server_only for d in dists)
    ]
    return sorted(modules)


_CHILD = r"""
import importlib.abc, json, sys
BLOCKED = set(json.loads(sys.argv[1]))

class _Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".", 1)[0] in BLOCKED:
            raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
        return None

sys.meta_path.insert(0, _Block())
import os, pathlib
ws = pathlib.Path(sys.argv[2])
os.environ["AGNES_LOCAL_DIR"] = str(ws)
os.environ["AGNES_CONFIG_DIR"] = str(ws / "_cfg")
import duckdb
db = ws / "user" / "duckdb" / "analytics.duckdb"
db.parent.mkdir(parents=True)
conn = duckdb.connect(str(db)); conn.execute("CREATE TABLE t AS SELECT * FROM range(7) r(n)"); conn.close()

import cli.main
from cli.mcp import server as S
from src.semantic.cache_render import render_semantic_cache

out = {
    "query_local": S.query_local("SELECT COUNT(*) AS n FROM t;")["rows"],
    "query_auto": S.query("SELECT COUNT(*) AS n FROM t", scope="auto"),
    "query_local_scope": S.query("SELECT COUNT(*) AS n FROM t", scope="local")["rows"],
    "snapshot_list": S.snapshot_list(),
    "disk_info": sorted(S.disk_info()),
    "skills_show": S.skills_show("agnes-data-querying")["name"],
    "leaked": sorted(m for m in sys.modules if m.split(".", 1)[0] in BLOCKED),
}
print("RESULT " + json.dumps(out))
"""


def test_the_block_list_holds_what_a_cli_only_install_lacks():
    blocked = server_only_modules()
    assert {"sqlglot", "fastapi", "sqlalchemy"} <= set(blocked)
    assert {"mako", "grpc"} <= set(blocked)
    assert not {"duckdb", "httpx", "mcp", "typer", "pyarrow", "yaml"} & set(blocked)


def test_local_mcp_tools_and_the_cli_import_without_the_server_dependencies(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, json.dumps(server_only_modules()), str(tmp_path)],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    result = json.loads(next(line for line in proc.stdout.splitlines() if line.startswith("RESULT "))[7:])
    assert result["query_local"] == [[7]]
    assert result["query_auto"]["rows"] == [[7]] and result["query_auto"]["scope"] == "local"
    assert result["query_local_scope"] == [[7]]
    assert result["snapshot_list"] == {"snapshots": []}
    assert "used_bytes" in result["disk_info"]
    assert result["skills_show"] == "agnes-data-querying"
    assert result["leaked"] == []
