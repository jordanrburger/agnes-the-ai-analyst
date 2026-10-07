import json
import shlex
import uuid

import pytest

from tests.remote.codex._fake_model import shell_call
from tests.remote.codex._sessions import (
    SELF_TOKENS,
    clean_uploads_after,
    ledger_counts,
    pin_model,
    read_text,
    rollout_path,
    rollout_usage,
    row_usage,
    session_key,
    wait_for,
    wait_processed,
)

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(11)]

PERSONA = "analyst_a"
EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PermissionRequest",
    "PostToolUse",
    "Stop",
    "PreCompact",
    "PostCompact",
    "SubagentStart",
    "SubagentStop",
    "SessionEnd",
)
RELIED_ON = ("SessionStart", "SessionEnd")
USAGE_HINTS = ("token", "usage")
PROBE = (
    "import json, sys\n"
    "payload = sys.stdin.read()\n"
    "with open(sys.argv[2], 'a') as fh:\n"
    "    fh.write(json.dumps({'event': sys.argv[1], 'payload': payload[:4000]}) + '\\n')\n"
)


def _install_probe(driver):
    probe = driver.root / "event_probe.py"
    probe.write_text(PROBE)
    log = driver.root / "events.jsonl"
    hooks_file = driver.home / ".codex" / "hooks.json"
    existing = json.loads(read_text(hooks_file) or "{}")
    hooks = existing.setdefault("hooks", {})
    for event in EVENTS:
        command = " ".join(shlex.quote(p) for p in ("/usr/bin/python3", str(probe), event, str(log)))
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": command, "timeout": 3}]})
    hooks_file.write_text(json.dumps(existing, indent=2))
    return log


def _payload_keys(raw: str) -> list[str]:
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return sorted(value) if isinstance(value, dict) else []


@pytest.mark.scenario("11.1")
@pytest.mark.matrix_row("usage-and-hook-metadata")
def test_event_inventory(onboarded, evidence):
    driver, ws = onboarded
    log = _install_probe(driver)
    run = driver.exec("inventory", cwd=ws, steps=[shell_call("echo agnes-inventory")])
    wait_for(lambda: '"SessionEnd"' in read_text(log), 30, 1)

    seen: dict[str, list[str]] = {}
    for line in read_text(log).splitlines():
        row = json.loads(line)
        seen.setdefault(row["event"], _payload_keys(row["payload"]))
    inventory = {
        event: {
            "state": "fired" if event in seen else "not observed",
            "payload_keys": seen.get(event, []),
            "usage_fields": [k for k in seen.get(event, []) if any(h in k.lower() for h in USAGE_HINTS)],
        }
        for event in EVENTS
    }
    evidence(
        inventory=inventory,
        not_exercised={
            "PreCompact/PostCompact": "the scripted session is far below the compaction threshold",
            "SubagentStart/SubagentStop": "the scripted model does not spawn a subagent",
            "PermissionRequest": "the scripted shell call runs inside the sandbox without an approval",
        },
        usage_substitute="per-turn token_count events in the rollout file (see 11.2)",
        rollout_usage=rollout_usage(driver.home, run.thread_id) if run.thread_id else None,
    )
    assert run.returncode == 0, (run.stdout + run.stderr)[-1500:]
    missing = [event for event in RELIED_ON if inventory[event]["state"] != "fired"]
    assert not missing, f"Agnes relies on these Codex hook events, which did not fire: {missing}"
    assert "transcript_path" in inventory["SessionEnd"]["payload_keys"], (
        "the SessionEnd payload must name the transcript the upload reads"
    )
    tool_events = [e for e in ("PreToolUse", "PostToolUse") if inventory[e]["state"] == "fired"]
    evidence(tool_events_fired=tool_events)


@pytest.mark.scenario("11.2")
def test_main_run_usage_on_the_server_matches_the_rollout(request, onboarded, seeder, remote_config, evidence):
    driver, ws = onboarded
    client = seeder.client(PERSONA)
    clean_uploads_after(request, client, ws)
    model = f"agnes-acceptance-usage-{uuid.uuid4().hex[:8]}"
    pin_model(driver.home, model)
    run = driver.exec("count tokens", cwd=ws, steps=[shell_call("echo agnes-usage")])
    assert run.returncode == 0 and run.thread_id, (run.stdout + run.stderr)[-1500:]
    assert run.usage.get("input_tokens", 0) > 0, "codex exec must report usage for the turn"
    assert wait_for(
        lambda: session_key(run.thread_id) in ledger_counts(ws),
        remote_config.upload_poll_s,
        remote_config.poll_interval_s,
    ), "the session must be uploaded"

    expected = rollout_usage(driver.home, run.thread_id)
    row = wait_processed(client, run.thread_id, remote_config.ingest_timeout_s, remote_config.poll_interval_s)
    body = client.get(SELF_TOKENS, params={"days": 1}).json()
    entry = next((m for m in body.get("by_model") or [] if m.get("model") == model), {})
    by_model = {k: int(entry.get(k) or 0) for k in ("input", "output", "cache_read", "cache_creation")}
    evidence(
        rollout=str(rollout_path(driver.home, run.thread_id)),
        exec_usage=run.usage,
        expected=expected,
        session_row=row_usage(row),
        tokens_tab=entry,
        gaps=["subagent usage: not exercised by the scripted model (see the subagent scenario)"],
    )
    assert expected is not None, "the local rollout must carry token usage"
    assert row.get("processed"), "the usage processor must summarise the session"
    assert row_usage(row) == expected, f"the session row {row_usage(row)} must equal the rollout {expected}"
    assert by_model == expected, f"the Tokens tab {by_model} must equal the rollout {expected}"


@pytest.mark.scenario("11.2")
def test_subagent_usage_on_the_server_matches_the_rollout():
    pytest.skip(
        "subagent usage needs a model that spawns a subagent; the scripted model cannot, "
        "so this half of 11.2 is a listed gap until a real-model task covers it"
    )
