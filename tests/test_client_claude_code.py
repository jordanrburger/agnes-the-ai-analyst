from cli import clients


def test_claude_code_adapter_is_registered_and_delegates_status(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    c = clients.get("claude-code")
    assert c.definition.id == "claude-code"
    rows = c.status_global()
    assert {r.capability for r in rows} >= {"plugins", "mcp", "instructions", "hooks"}
    assert all(r.client == "claude-code" for r in rows)


def test_converge_rows_round_trip_to_legacy_stage_names(monkeypatch):
    from cli.commands import global_scope as gs

    def fake(*, want_hook, force, report):
        report.append({"stage": "rails", "status": "added", "detail": "x"})
        report.append({"stage": "hook", "status": "ok", "detail": "y"})

    monkeypatch.setattr(gs, "_converge_claude_code", fake)
    out: list[dict] = []
    gs.run_convergence(want_hook=True, force=False, report=out, clients=["claude-code"])
    assert out == [
        {"stage": "rails", "status": "added", "detail": "x"},
        {"stage": "hook", "status": "ok", "detail": "y"},
    ]
    rep = clients.get("claude-code").converge_global(want_hook=True, cli_access=True, mcp_required=True, force=False)
    assert [r.capability for r in rep.rows] == ["instructions", "hooks"]
