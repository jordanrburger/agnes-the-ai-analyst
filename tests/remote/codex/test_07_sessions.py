import json
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.remote.codex._fake_model import shell_call
from tests.remote.codex._sessions import (
    LEDGER,
    PRIVATE_LIST,
    PRIVATE_SKIPPED,
    RETRACT_UNSUPPORTED,
    RETRACTED,
    SELF_TOKENS,
    UNPRICED_LABEL,
    calls_since,
    clean_uploads_after,
    column,
    command_of,
    global_enable,
    ledger_counts,
    ledger_rows,
    pin_model,
    push_json,
    read_text,
    rollout_model,
    rollout_path,
    rollout_usage,
    row_usage,
    server_names,
    session_file,
    session_key,
    set_export,
    update_json,
    wait_for,
    wait_processed,
)

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(7)]


def _hook_started_update(driver, start: int) -> bool:
    calls = driver.invocations()[start:]
    hook_at = next(
        (i for i, c in enumerate(calls) if command_of(c.get("args") or [])[:2] == ["hook", "session-start"]), None
    )
    if hook_at is None:
        return False
    return any(
        command_of(c.get("args") or [])[:1] == ["update"]
        and ("hook" in (c.get("parent") or "") or (c.get("args") or [])[:1] == ["--profile"])
        for c in calls[hook_at + 1 :]
    )


PERSONA = "analyst_a"


@pytest.fixture
def client(seeder):
    return seeder.client(PERSONA)


@pytest.fixture
def session_ws(request, onboarded, client):
    driver, ws = onboarded
    clean_uploads_after(request, client, ws)
    return driver, ws


def _codex_on_server(client) -> set[str]:
    return {name for name in server_names(client) if name.startswith("codex-")}


def _uploaded(ws, thread_id: str, remote_config) -> bool:
    return wait_for(
        lambda: session_key(thread_id) in ledger_counts(ws), remote_config.upload_poll_s, remote_config.poll_interval_s
    )


def _ok(run) -> str:
    return (run.stdout + run.stderr)[-1500:]


@pytest.mark.scenario("7.1")
@pytest.mark.matrix_row("enable-update-no-upload")
def test_update_session_start_and_enable_upload_nothing(session_ws, client, remote_config, evidence):
    driver, ws = session_ws
    bait = driver.exec("an unreviewed-hooks session that stays on disk", cwd=ws, steps=[], hooks=False)
    assert bait.returncode == 0 and bait.thread_id, _ok(bait)
    assert rollout_path(driver.home, bait.thread_id), "setup: the session must leave a rollout to upload"
    assert session_key(bait.thread_id) not in ledger_counts(ws), "setup: without hooks nothing may upload it"

    ledger_before = read_text(ws / LEDGER)
    server_before = _codex_on_server(client)
    start = len(driver.invocations())

    update = driver.agnes("update", "--quiet", cwd=ws, timeout=900)
    enable = global_enable(driver)
    hook = driver.agnes("hook", "session-start", "--client", "codex", cwd=ws, timeout=120)
    hook_update = wait_for(
        lambda: _hook_started_update(driver, start),
        120,
        remote_config.poll_interval_s,
    )
    settled, _last = update_json(driver, ws)

    pushes = calls_since(driver, start, "push")
    ledger_after = read_text(ws / LEDGER)
    server_after = _codex_on_server(client)
    evidence(
        bait=bait.thread_id,
        update_rc=update.returncode,
        enable_rc=enable.returncode,
        hook_rc=hook.returncode,
        hook_started_update=hook_update,
        invocations=[c["args"] for c in driver.invocations()[start:]],
        new_on_server=sorted(server_after - server_before),
    )
    assert update.returncode == 0, _ok(update)
    assert enable.returncode == 0, _ok(enable)
    assert hook.returncode == 0, _ok(hook)
    assert hook_update, "the session-start hook must start a detached `agnes update`"
    assert settled is not None, "the detached update must finish so its effects can be checked"
    assert not pushes, f"no `agnes push` may run on update, enable or session start: {pushes}"
    assert ledger_after == ledger_before, "the upload ledger must be unchanged"
    assert server_after == server_before, f"new Codex sessions appeared on the server: {server_after - server_before}"

    summary, last = push_json(driver, ws)
    assert summary is not None, _ok(last)
    assert session_key(bait.thread_id) in ledger_counts(ws), (
        f"control: a manual push must upload the waiting session, so the check above was not vacuous: {summary}"
    )


@pytest.mark.scenario("7.2")
def test_session_end_uploads_a_codex_transcript_with_matching_usage(
    session_ws, client, admin, personas, remote_config, evidence
):
    driver, ws = session_ws
    run = driver.exec("say hello", cwd=ws, steps=[])
    assert run.returncode == 0 and run.thread_id, _ok(run)
    assert _uploaded(ws, run.thread_id, remote_config), (
        f"the SessionEnd hook must upload {session_key(run.thread_id)} within {remote_config.upload_poll_s}s"
    )

    name = session_file(run.thread_id)
    download = admin.get(f"/api/admin/users/{personas[PERSONA].user_id}/sessions/{name}/download")
    assert download.status_code == 200, f"the uploaded transcript must download, got {download.status_code}"
    first = json.loads(download.text.splitlines()[0])
    assert first.get("type") == "session_meta" and (first.get("payload") or {}).get("id") == run.thread_id, (
        "the stored file must be the Codex rollout of this session"
    )

    row = wait_processed(client, run.thread_id, remote_config.ingest_timeout_s, remote_config.poll_interval_s)
    expected = rollout_usage(driver.home, run.thread_id)
    model = rollout_model(driver.home, run.thread_id)
    evidence(thread=run.thread_id, row=row, expected=expected, model=model)
    assert row.get("processed"), f"the usage processor must summarise {name} within {remote_config.ingest_timeout_s}s"
    assert expected is not None, "the local rollout must carry token usage"
    assert row_usage(row) == expected, f"Activity usage {row_usage(row)} must equal the rollout's {expected}"
    assert row.get("primary_model") == model, "the server must read the model from the Codex rollout"


@pytest.mark.scenario("7.3")
def test_export_policy_off_uploads_nothing_even_on_a_manual_push(session_ws, client, remote_config, evidence):
    driver, ws = session_ws
    set_export(ws, False)
    (ws / ".claude" / "CLAUDE.local.md").write_text("export-off probe\n", encoding="utf-8")
    start = len(driver.invocations())
    run = driver.exec("say hello while export is off", cwd=ws, steps=[])
    assert run.returncode == 0 and run.thread_id, _ok(run)
    hook_push = wait_for(lambda: calls_since(driver, start, "push"), 120, remote_config.poll_interval_s)
    summary, last = push_json(driver, ws)
    evidence(thread=run.thread_id, hook_push=bool(hook_push), summary=summary)
    assert hook_push, "the SessionEnd hook must still run `agnes push`"
    assert summary is not None, _ok(last)
    assert summary.get("sessions") == 0, summary
    assert summary.get("local_md") is False, summary
    assert (summary.get("content_export") or {}).get("enabled") is False, summary
    assert session_key(run.thread_id) not in ledger_counts(ws)
    assert session_file(run.thread_id) not in server_names(client)


@pytest.mark.scenario("7.4")
def test_session_marked_private_mid_run_is_never_uploaded(session_ws, client, remote_config, evidence):
    driver, ws = session_ws
    run = driver.exec(
        "think about salaries, then make this private",
        cwd=ws,
        steps=[shell_call("sleep 10"), shell_call("agnes mark-private")],
    )
    assert run.returncode == 0 and run.thread_id, _ok(run)
    marked = run.thread_id in set(read_text(ws / PRIVATE_LIST).split())
    skipped = wait_for(
        lambda: run.thread_id in column(ws / PRIVATE_SKIPPED, 1),
        remote_config.upload_poll_s,
        remote_config.poll_interval_s,
    )
    evidence(thread=run.thread_id, marked=marked, skipped_by_push=skipped, outputs=[o[:300] for o in run.tool_outputs])
    assert marked, "`agnes mark-private` run by Codex must mark the session it runs in"
    assert skipped, "the SessionEnd push must skip the private session and record it"
    assert session_key(run.thread_id) not in ledger_counts(ws)
    assert session_file(run.thread_id) not in server_names(client)


@pytest.mark.scenario("7.4")
def test_marking_an_uploaded_session_private_removes_it_from_the_server(session_ws, client, remote_config, evidence):
    driver, ws = session_ws
    run = driver.exec("say hello", cwd=ws, steps=[])
    assert run.returncode == 0 and run.thread_id, _ok(run)
    assert _uploaded(ws, run.thread_id, remote_config), "setup: the session must be uploaded"
    assert wait_for(lambda: session_file(run.thread_id) in server_names(client), 60, remote_config.poll_interval_s), (
        "setup: the session must be on the server"
    )

    retract = driver.agnes("mark-private", "--session", run.thread_id, cwd=ws, timeout=120)
    output = retract.stdout + retract.stderr
    evidence(thread=run.thread_id, tail=output[-500:])
    if RETRACT_UNSUPPORTED in output:
        pytest.skip("the instance does not offer session retraction (no `session-retract` capability)")
    assert retract.returncode == 0, output[-1500:]
    assert session_key(run.thread_id) in column(ws / RETRACTED, 1), "the retraction must be recorded"
    assert session_file(run.thread_id) not in server_names(client), "the server copy must be gone"


@pytest.mark.scenario("7.5")
def test_a_model_without_a_price_table_costs_unknown_not_zero(session_ws, client, remote_config, evidence):
    driver, ws = session_ws
    model = f"agnes-acceptance-unpriced-{uuid.uuid4().hex[:8]}"
    pin_model(driver.home, model)
    run = driver.exec("say hello", cwd=ws, steps=[])
    assert run.returncode == 0 and run.thread_id, _ok(run)
    assert _uploaded(ws, run.thread_id, remote_config), "setup: the session must be uploaded"
    row = wait_processed(client, run.thread_id, remote_config.ingest_timeout_s, remote_config.poll_interval_s)
    assert row.get("processed"), "setup: the usage processor must summarise the session"
    assert row.get("primary_model") == model, f"setup: the session must run on {model}, got {row.get('primary_model')}"

    body = client.get(SELF_TOKENS, params={"days": 1}).json()
    entry = next((m for m in body.get("by_model") or [] if m.get("model") == model), {})
    evidence(model=model, entry=entry, totals=body.get("totals"))
    assert entry, f"{SELF_TOKENS} must list {model}"
    assert entry.get("cost_usd") is None, f"an unpriced model must not get a cost, got {entry.get('cost_usd')}"
    assert entry.get("cost_label") == UNPRICED_LABEL
    assert (body.get("totals") or {}).get("cost_complete") is False, "the total must say it is incomplete"


@pytest.mark.scenario("7.6")
def test_two_concurrent_sessions_upload_once_each_without_double_usage(session_ws, client, remote_config, evidence):
    driver, ws = session_ws
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda n: driver.exec(f"concurrent {n}", cwd=ws, steps=[]), range(2)))
    for run in runs:
        assert run.returncode == 0 and run.thread_id, _ok(run)
    keys = [session_key(r.thread_id) for r in runs]
    missing: list[str] = list(keys)

    def _all_uploaded() -> bool:
        counts = ledger_counts(ws)
        missing[:] = [k for k in keys if k not in counts]
        return not missing

    by_hooks = wait_for(_all_uploaded, remote_config.upload_poll_s, remote_config.poll_interval_s)
    assert by_hooks, f"each concurrent session's SessionEnd hook must upload it; not uploaded: {missing}"

    rows = ledger_rows(ws)
    repeated = [pair for pair, n in Counter(rows).items() if pair[0] in keys and n > 1]
    names = server_names(client)
    processed = {
        r.thread_id: wait_processed(client, r.thread_id, remote_config.ingest_timeout_s, remote_config.poll_interval_s)
        for r in runs
    }
    expected = {r.thread_id: rollout_usage(driver.home, r.thread_id) for r in runs}
    evidence(
        uploaded_by_hooks=by_hooks,
        ledger=[pair for pair in rows if pair[0] in keys],
        usage={t: row_usage(row) for t, row in processed.items()},
        expected=expected,
    )
    assert not repeated, f"the same bytes were uploaded twice: {repeated}"
    for run in runs:
        assert names.count(session_file(run.thread_id)) == 1, f"{session_file(run.thread_id)} must be listed once"
        assert processed[run.thread_id].get("processed"), "each session must be summarised"
        assert row_usage(processed[run.thread_id]) == expected[run.thread_id], "usage must not be doubled"
