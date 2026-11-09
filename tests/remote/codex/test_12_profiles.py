import json
import re
import shutil
import tomllib

import pytest

from tests.remote.codex._sessions import (
    POLICY,
    clean_uploads_after,
    go_offline,
    last_json,
    ledger_counts,
    mint_pat,
    read_text,
    session_key,
    update_json,
    wait_for,
)

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(12)]

SECOND = "second"
MANIFEST = (".agnes", "workspace.json")
SPLIT_MARKER = (".agnes", "instructions-split")
PERSONAL = "PERSONAL-12-4"


def _tail(done) -> str:
    return (done.stdout + done.stderr)[-1500:]


def _whoami(driver, *profile: str) -> dict:
    return last_json(driver.agnes(*profile, "auth", "whoami", "--json")) or {}


def _errors(report: dict | None) -> list[dict]:
    return [s for s in (report or {}).get("steps") or [] if s.get("status") == "error"]


def _manifest(ws) -> dict:
    return json.loads(ws.joinpath(*MANIFEST).read_text(encoding="utf-8"))


@pytest.mark.scenario("12.1")
def test_signing_out_one_profile_keeps_the_other(request, driver, seeder, admin, personas, remote_config, evidence):
    pat, pat_id = mint_pat(seeder, "analyst_b", f"{remote_config.prefix}codex-profile")
    request.addfinalizer(lambda: admin.delete(f"/auth/admin/tokens/{pat_id}"))
    login = driver.agnes(
        "--profile", SECOND, "auth", "import-token", "--server", remote_config.base_url, input=pat + "\n"
    )
    assert login.returncode == 0, _tail(login)

    before_a, before_b = _whoami(driver), _whoami(driver, "--profile", SECOND)
    logout = driver.agnes("--profile", SECOND, "auth", "logout", "--json")
    after_a = _whoami(driver)
    after_b = last_json(driver.agnes("--profile", SECOND, "auth", "status", "--json")) or {}
    evidence(
        before={"default": before_a.get("email"), SECOND: before_b.get("email")},
        after_default=after_a.get("email"),
        after_second=after_b,
    )
    assert before_a.get("email") == personas["analyst_a"].email, before_a
    assert before_b.get("email") == personas["analyst_b"].email, before_b
    assert logout.returncode == 0, _tail(logout)
    assert after_b.get("signed_in") is False, after_b
    assert after_a.get("email") == personas["analyst_a"].email, after_a
    assert after_a.get("source") == "server", "the default profile must still be signed in on the server"


@pytest.mark.scenario("12.2")
def test_offline_is_explicit_with_last_known_identity_and_freshness(onboarded, personas, remote_config, evidence):
    driver, ws = onboarded
    go_offline(driver, remote_config.base_url)
    whoami = driver.agnes("auth", "whoami", cwd=ws)
    whoami_json = last_json(driver.agnes("auth", "whoami", "--json", cwd=ws)) or {}
    auth = last_json(driver.agnes("auth", "status", "--json", cwd=ws)) or {}
    status = last_json(driver.agnes("status", "--json", cwd=ws, timeout=180)) or {}
    evidence(whoami=_tail(whoami)[-600:], whoami_json=whoami_json, auth=auth, status=status)
    assert "offline" in whoami.stdout.lower(), f"`agnes auth whoami` must say it is offline: {_tail(whoami)}"
    assert whoami_json.get("source") == "cached_token", whoami_json
    assert whoami_json.get("email") == personas["analyst_a"].email, whoami_json
    assert auth.get("signed_in") is True, f"a network outage must not sign the user out: {auth}"
    assert "last_synced" in status, f"`agnes status --json` must report data freshness offline: {status}"
    assert status.get("account_id") == "", f"offline status must not guess the account: {status}"


@pytest.mark.scenario("12.3")
def test_update_on_a_workspace_from_an_older_cli(onboarded, evidence):
    driver, ws = onboarded
    manifest = _manifest(ws)
    manifest["created_by"] = "0.80.0"
    ws.joinpath(*MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (ws / POLICY).unlink()

    report, last = update_json(driver, ws)
    steps = (report or {}).get("steps") or []
    export = next((s for s in steps if s.get("stage") == "content-export"), {})
    policy = json.loads(read_text(ws / POLICY) or "{}")
    after = _manifest(ws)
    evidence(steps=steps, policy=policy, manifest=after)
    assert report is not None and last.returncode == 0, _tail(last)
    assert not _errors(report), f"update on an older workspace must not fail: {_errors(report)}"
    assert export.get("status") == "recorded", f"the missing export policy must be recorded: {export}"
    assert policy.get("session_content_export") is True and policy.get("recorded_by") == "agnes update", policy
    assert after.get("workspace_id") == manifest["workspace_id"], "update must keep the workspace identity"
    assert "codex" in (after.get("clients") or []), after


@pytest.mark.scenario("12.4")
def test_template_update_keeps_personal_files(onboarded, evidence):
    driver, ws = onboarded
    local = ws / ".claude" / "CLAUDE.local.md"
    local.write_text(read_text(local) + f"\n{PERSONAL}\n", encoding="utf-8")
    skill = ws / ".claude" / "skills" / "personal-12-4"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: personal-12-4\ndescription: {PERSONAL}\n---\n{PERSONAL}\n", encoding="utf-8"
    )

    report, last = update_json(driver, ws)
    link = ws / ".agents" / "skills" / "personal-12-4"
    evidence(steps=(report or {}).get("steps"), skill_linked=link.exists())
    assert report is not None and last.returncode == 0, _tail(last)
    assert not _errors(report), _errors(report)
    assert PERSONAL in read_text(local), "CLAUDE.local.md must keep the personal line"
    assert PERSONAL in read_text(skill / "SKILL.md"), "the personal skill must be kept"
    assert link.exists() and PERSONAL in read_text(link / "SKILL.md"), "Codex must still see the personal skill"


@pytest.mark.scenario("12.4")
def test_template_update_keeps_a_personal_edit_to_agents_md(onboarded, evidence):
    driver, ws = onboarded
    if not ws.joinpath(*SPLIT_MARKER).is_file():
        pytest.skip("the workspace runs an admin template (override mode); its 3-way merge is a template scenario")
    agents = ws / "AGENTS.md"
    agents.write_text(read_text(agents) + f"\n{PERSONAL}\n", encoding="utf-8")

    report, last = update_json(driver, ws)
    backups = sorted(p.name for p in ws.glob("AGENTS.md*") if p.name != "AGENTS.md")
    kept_in = [p.name for p in ws.glob("AGENTS.md*") if PERSONAL in read_text(p)]
    evidence(steps=(report or {}).get("steps"), backups=backups, kept_in=kept_in)
    assert report is not None and last.returncode == 0, _tail(last)
    assert kept_in, "a template refresh must keep the personal edit in AGENTS.md or in a backup next to it"


@pytest.fixture
def second_ws(onboarded):
    driver, ws = onboarded
    second = driver.workspace("second-ws")
    done = driver.onboard(second)
    assert done.returncode == 0, _tail(done)
    return driver, ws, second


@pytest.mark.scenario("12.5")
def test_a_second_workspace_shares_the_global_connections(second_ws, evidence):
    driver, first, second = second_ws
    raw = read_text(driver.home / ".codex" / "config.toml")
    servers = tomllib.loads(raw).get("mcp_servers") or {}
    ids = {_manifest(first)["workspace_id"], _manifest(second)["workspace_id"]}
    evidence(mcp_servers=sorted(servers), workspace_ids=sorted(ids), git=(second / ".git").exists())
    assert not (second / ".git").exists(), "setup: the second workspace has no Git"
    assert raw.count("[mcp_servers.agnes]") == 1, "the user config must hold one Agnes stdio server"
    assert {"agnes", "agnes_server"} <= set(servers), sorted(servers)
    assert len(ids) == 2, "each workspace must keep its own identity"
    assert (second / POLICY).is_file() and (first / POLICY).is_file(), "each workspace records its own policy"


@pytest.mark.scenario("12.5")
def test_each_workspace_keeps_its_own_upload_log(request, second_ws, seeder, remote_config, evidence):
    driver, first, second = second_ws
    clean_uploads_after(request, seeder.client("analyst_a"), first, second)
    runs = {}
    for ws in (second, first):
        run = driver.exec(f"hello from {ws.name}", cwd=ws, steps=[])
        assert run.returncode == 0 and run.thread_id, _tail(run)
        runs[ws] = run.thread_id
    for ws, thread_id in runs.items():
        wait_for(
            lambda ws=ws, thread_id=thread_id: session_key(thread_id) in ledger_counts(ws),
            remote_config.upload_poll_s,
            remote_config.poll_interval_s,
        )
    placed = {ws.name: {other.name: session_key(t) in ledger_counts(ws) for other, t in runs.items()} for ws in runs}
    evidence(placed=placed)
    for ws, thread_id in runs.items():
        other = next(o for o in runs if o != ws)
        assert session_key(thread_id) in ledger_counts(ws), f"the session run in {ws.name} must upload from it"
        assert session_key(thread_id) not in ledger_counts(other), f"{ws.name}'s session must not land in {other.name}"


@pytest.mark.scenario("12.5")
def test_a_moved_workspace_is_refused_until_bound_again(request, onboarded, seeder, remote_config, evidence):
    driver, ws = onboarded
    moved = ws.parent / "moved-ws"
    shutil.move(str(ws), str(moved))
    moved = moved.resolve()
    driver.trust(moved)
    clean_uploads_after(request, seeder.client("analyst_a"), moved)

    refused = driver.agnes("update", "--json", cwd=moved, timeout=300)
    hint = re.search(r"run agnes (--profile \S+ init --force --server-url \S+)", refused.stderr)
    assert hint, f"the refusal must name the command that binds the workspace again: {_tail(refused)}"
    bound = driver.agnes(*hint.group(1).split(), cwd=moved, timeout=600)
    onboarded_again = driver.onboard(moved)
    report, last = update_json(driver, moved)
    run = driver.exec("hello from the moved workspace", cwd=moved, steps=[])
    uploaded = run.thread_id and wait_for(
        lambda: session_key(run.thread_id) in ledger_counts(moved),
        remote_config.upload_poll_s,
        remote_config.poll_interval_s,
    )
    evidence(refused=_tail(refused), steps=(report or {}).get("steps"), thread=run.thread_id, uploaded=bool(uploaded))
    assert refused.returncode != 0, "a moved workspace must be refused until it is bound again"
    assert bound.returncode == 0, _tail(bound)
    assert onboarded_again.returncode == 0, _tail(onboarded_again)
    assert report is not None and last.returncode == 0, _tail(last)
    assert not _errors(report), _errors(report)
    assert run.returncode == 0 and run.thread_id, _tail(run)
    assert uploaded, "a session in the bound-again workspace must upload"
