import os

import pytest

from tests.remote.codex._fake_model import mcp_call
from tests.remote.codex._sessions import go_offline, last_json, mint_pat, swap_token, update_json

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(9)]

GREEN_STATES = ("ok", "awaiting_review", "disabled")
UNREACHABLE = "Can't reach the agnes server"
SIGN_IN = "agnes auth login"


def _tail(done) -> str:
    return (done.stdout + done.stderr)[-1500:]


@pytest.mark.scenario("9.1")
def test_update_upgrade_doctor_and_status_are_green(onboarded, evidence):
    driver, ws = onboarded
    report, last = update_json(driver, ws)
    upgrade = driver.agnes("self-upgrade", "--check-only", cwd=ws)
    doctor = last_json(driver.agnes("doctor", "--json", cwd=ws, timeout=300)) or {}
    status = last_json(driver.agnes("status", "--json", cwd=ws)) or {}

    steps = (report or {}).get("steps") or []
    errors = [s for s in steps if s.get("status") == "error"]
    client = doctor.get("client") or {}
    rows = [r for r in client.get("clients") or [] if r.get("client") == "codex"]
    bad = [r for r in rows if r.get("state") not in GREEN_STATES]
    evidence(update_steps=steps, upgrade=_tail(upgrade)[-500:], codex_rows=rows, status=status)
    assert report is not None and last.returncode == 0, _tail(last)
    assert not errors, f"agnes update reported failing steps: {errors}"
    assert upgrade.returncode == 0, f"the CLI the instance serves must be current: {_tail(upgrade)}"
    assert (client.get("auth") or {}).get("verified") is True, client.get("auth")
    assert rows, "doctor must report the Codex client"
    assert not bad, f"Codex client rows that are not green: {bad}"
    assert status.get("initialized") is True, status


@pytest.mark.scenario("9.2")
def test_unreachable_server_gives_a_readable_error_and_nothing_crashes(onboarded, remote_config, evidence):
    driver, ws = onboarded
    go_offline(driver, remote_config.base_url)
    catalog = driver.agnes("catalog", "--json", cwd=ws, timeout=180)
    run = driver.exec("list the catalog", cwd=ws, steps=[mcp_call("agnes_server", "catalog", {})], timeout=300)
    output = run.tool_outputs[0] if run.tool_outputs else ""
    evidence(
        cli=(catalog.stdout + catalog.stderr)[-800:],
        codex_rc=run.returncode,
        codex_answer=run.answer,
        codex_tool_output=output[:800],
    )
    assert catalog.returncode != 0, "a CLI call to an unreachable server must fail"
    assert UNREACHABLE in catalog.stdout + catalog.stderr, _tail(catalog)
    assert "Traceback" not in catalog.stdout + catalog.stderr
    assert run.returncode == 0, f"Codex must survive the outage: {_tail(run)}"
    assert run.answer == "E2E-DONE", "the turn must complete after the failed tool call"
    assert len(run.tool_outputs) == 1 and output, "the model must get the failure back as a tool result"
    assert "Traceback" not in output


@pytest.fixture
def revoked(request, onboarded, seeder, admin, remote_config):
    driver, ws = onboarded
    pat, pat_id = mint_pat(seeder, "analyst_a", f"{remote_config.prefix}codex-revoked")
    request.addfinalizer(lambda: admin.delete(f"/auth/admin/tokens/{pat_id}"))
    swap_token(driver, pat)
    revoke = admin.delete(f"/auth/admin/tokens/{pat_id}")
    assert revoke.status_code in (200, 204), f"setup: revoking the PAT must succeed, got {revoke.status_code}"
    return driver, ws


@pytest.mark.scenario("9.3")
def test_revoked_pat_doctor_and_session_start_ask_to_sign_in(revoked, evidence):
    driver, ws = revoked
    doctor = last_json(driver.agnes("doctor", "--json", cwd=ws, timeout=300)) or {}
    auth = last_json(driver.agnes("auth", "status", "--json", cwd=ws)) or {}
    report, _last = update_json(driver, ws)
    notice = driver.agnes("hook", "session-start", "--client", "codex", cwd=ws, timeout=120)

    doctor_auth = (doctor.get("client") or {}).get("auth") or {}
    context = ((last_json(notice) or {}).get("hookSpecificOutput") or {}).get("additionalContext") or ""
    evidence(
        doctor_auth=doctor_auth,
        auth_status=auth,
        update_steps=(report or {}).get("steps"),
        session_start=context[:1500],
    )
    assert doctor_auth.get("verified") is False, doctor_auth
    assert SIGN_IN in str(doctor_auth.get("detail")), doctor_auth
    assert auth.get("signed_in") is False, auth
    assert SIGN_IN in context, f"the session-start notice must ask for sign-in: {_tail(notice)}"


@pytest.mark.scenario("9.3")
def test_revoked_pat_status_asks_to_sign_in(revoked, evidence):
    driver, ws = revoked
    status = driver.agnes("status", cwd=ws)
    evidence(status=_tail(status)[-800:])
    assert status.returncode == 0, _tail(status)
    assert SIGN_IN in status.stdout + status.stderr, f"`agnes status` must ask for sign-in: {_tail(status)}"


@pytest.mark.scenario("9.4")
def test_vpn_checklist():
    if os.environ.get("AGNES_RC_VPN") != "1":
        pytest.skip("VPN scenario runs only on a machine inside a VPN-only network (AGNES_RC_VPN=1)")
    pytest.skip(
        "VPN checks (disconnect/reconnect, internal DNS, corporate TLS interception for the Agnes CLI and Codex, "
        "the sandbox proxy reaching an internal host) are recorded through the manual result recorder"
    )
