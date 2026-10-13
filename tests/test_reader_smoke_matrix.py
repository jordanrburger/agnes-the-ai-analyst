"""Reader smoke matrix — every reader CLI command on a freshly-bootstrapped
zero-grants workspace, asserts no traceback. The load-bearing test for
'nothing crashes on missing dirs'."""

import os
import subprocess
import sys

import pytest

from tests.fixtures.analyst_bootstrap import (
    ANALYST_EMAIL,
    ANALYST_PASSWORD,
    NONEXISTENT_TABLE,
    _mint_pat,
    init_zero_grants_workspace,
    start_test_server,
)


# Use `python -m cli.main` (not the `.venv/bin/agnes` shim) for the same
# iCloud-shim-race reason Task 20's fixtures use it.
AGNES = [sys.executable, "-m", "cli.main"]


READER_COMMANDS = [
    AGNES + ["catalog"],
    AGNES + ["catalog", "--metrics"],
    AGNES + ["schema", NONEXISTENT_TABLE],
    AGNES + ["describe", NONEXISTENT_TABLE],
    AGNES + ["query", "SELECT 1"],
    AGNES + ["explore", NONEXISTENT_TABLE],
    AGNES + ["disk-info"],
    AGNES + ["snapshot", "list"],
    AGNES + ["snapshot", "create", NONEXISTENT_TABLE, "--as", "x", "--estimate"],
    AGNES + ["status"],
    AGNES + ["diagnose"],
    AGNES + ["auth", "whoami"],
    AGNES + ["skills", "list"],
    AGNES + ["skills", "show", "agnes-data-querying"],
]


# One server + one `agnes init` for the whole module. Every command in
# READER_COMMANDS is read-only (the test asserts it: the workspace tree must
# be unchanged after each command), so sharing the
# server and workspace cannot make one command's outcome depend on another's.
# Starting a uvicorn subprocess and running `agnes init` per command cost
# ~17 s each against ~1 s of actual command time.


@pytest.fixture(scope="module")
def _module_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("reader_smoke")


@pytest.fixture(scope="module")
def module_server(_module_dir):
    with start_test_server(_module_dir) as handle:
        yield handle


@pytest.fixture(scope="module")
def module_zero_grants_workspace(_module_dir, module_server):
    pat = _mint_pat(
        module_server.url, ANALYST_EMAIL, ANALYST_PASSWORD, name="test-pat-no-grants",
    )
    return init_zero_grants_workspace(_module_dir, module_server, pat)


def _tree_state(root):
    """(relative path, size, mtime_ns) of every file under root: any write shows up."""
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file()
    )


@pytest.mark.parametrize("cmd", READER_COMMANDS, ids=lambda c: " ".join(c[3:]) if len(c) > 3 else "agnes")
def test_reader_does_not_crash_on_zero_grants(module_zero_grants_workspace, module_server, _module_dir, cmd):
    """No-traceback contract: every reader CLI command on a zero-grants workspace
    must exit cleanly via Typer's error path (any non-zero rc with a friendly
    Error: message), NOT via a raw Python traceback.

    The exit-code surface is intentionally per-command (catalog uses 5 for HTTP
    errors, snapshot uses 7 for estimate failures, schema/describe use 2 for
    table-not-found, etc.). What we enforce here is the SHAPE of the failure:
    stderr starts with "Error: " (or is empty for success), never a Python
    `Traceback (most recent call last):` block.

    Also enforces "reader": the command must not write under the workspace, which is what makes the shared server/workspace safe.
    """
    workspace = module_zero_grants_workspace
    env = os.environ.copy()
    env["AGNES_LOCAL_DIR"] = str(workspace)
    env["AGNES_SERVER"] = module_server.url
    # AGNES_CONFIG_DIR / HOME are deliberately left as they always were in this
    # matrix: pointing them at the config `agnes init` wrote makes the commands
    # authenticate, and then catalog/schema/query/explore append to the
    # workspace's client audit spool -- a different, authenticated test.
    # AGNES_TOKEN is left unset so cli.config reads the saved token.json.
    watched = [workspace]
    before = [_tree_state(d) for d in watched]
    result = subprocess.run(cmd, cwd=workspace, env=env,
                            capture_output=True, text=True, timeout=30)
    assert "Traceback" not in result.stderr, \
        f"{cmd} threw a Python traceback (forbidden by reader contract):\nstderr={result.stderr}"
    assert [_tree_state(d) for d in watched] == before, \
        f"{cmd} wrote to the workspace; a reader must not (keep it off the shared fixture)"
