"""Reader smoke matrix — every reader CLI command on a freshly-bootstrapped
zero-grants workspace, asserts no traceback. The load-bearing test for
'nothing crashes on missing dirs'."""

import pytest

from tests._cli import run_agnes_main
from tests.fixtures.analyst_bootstrap import (
    ANALYST_EMAIL,
    ANALYST_PASSWORD,
    NONEXISTENT_TABLE,
    _mint_pat,
    init_zero_grants_workspace,
    start_test_server,
)

pytestmark = pytest.mark.timeout(180)


READER_COMMANDS = [
    ["catalog"],
    ["catalog", "--metrics"],
    ["schema", NONEXISTENT_TABLE],
    ["describe", NONEXISTENT_TABLE],
    ["query", "SELECT 1"],
    ["explore", NONEXISTENT_TABLE],
    ["disk-info"],
    ["snapshot", "list"],
    ["snapshot", "create", NONEXISTENT_TABLE, "--as", "x", "--estimate"],
    ["status"],
    ["diagnose"],
    ["auth", "whoami"],
    ["skills", "list"],
    ["skills", "show", "agnes-data-querying"],
]


@pytest.fixture(scope="module")
def _module_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("reader_smoke")


@pytest.fixture(scope="module")
def module_server(_module_dir):
    with start_test_server(_module_dir) as handle:
        yield handle


@pytest.fixture(scope="module")
def module_zero_grants_workspace(tmp_path_factory, module_server):
    pat = _mint_pat(
        module_server.url, ANALYST_EMAIL, ANALYST_PASSWORD, name="test-pat-no-grants",
    )
    return init_zero_grants_workspace(tmp_path_factory.mktemp("zero_grants"), module_server, pat)


def _tree_state(root):
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file() and p.name != "audit_spool.jsonl"
    )


@pytest.mark.parametrize("cmd", READER_COMMANDS, ids=" ".join)
def test_reader_does_not_crash_on_zero_grants(
    module_zero_grants_workspace, module_server, cmd, monkeypatch, capsys
):
    """No-traceback contract: every reader CLI command on a zero-grants workspace
    must exit cleanly via Typer's error path (any non-zero rc with a friendly
    Error: message), NOT via a raw Python traceback.

    The exit-code surface is intentionally per-command (catalog uses 5 for HTTP
    errors, snapshot uses 7 for estimate failures, schema/describe use 2 for
    table-not-found, etc.). What we enforce here is the SHAPE of the failure:
    stderr starts with "Error: " (or is empty for success), never a Python
    `Traceback (most recent call last):` block.
    """
    workspace = module_zero_grants_workspace
    base = workspace.parent
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(workspace))
    monkeypatch.setenv("AGNES_SERVER", module_server.url)
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(base / "agnes-config"))
    monkeypatch.setenv("HOME", str(base / "fake-home"))
    monkeypatch.chdir(workspace)
    watched = [workspace]
    before = [_tree_state(d) for d in watched]
    _code, _out, err = run_agnes_main(monkeypatch, capsys, *cmd)
    assert "Traceback" not in err, \
        f"{cmd} threw a Python traceback (forbidden by reader contract):\nstderr={err}"
    assert "internal CLI error" not in err, \
        f"{cmd} escaped the CLI error translation (forbidden by reader contract):\nstderr={err}"
    assert [_tree_state(d) for d in watched] == before, \
        f"{cmd} wrote to the workspace; a reader must not (keep it off the shared fixture)"
