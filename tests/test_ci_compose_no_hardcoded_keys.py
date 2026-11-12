from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CI_OVERLAY = "docker-compose.ci.yml"
SIGNING_KEYS = ("JWT_SECRET_KEY", "SESSION_SECRET")
WORKFLOWS = ("ci.yml", "release.yml")


def _overlay_environment() -> dict[str, str]:
    overlay = yaml.safe_load((ROOT / CI_OVERLAY).read_text())
    entries = overlay["services"]["app"]["environment"]
    return dict(entry.split("=", 1) for entry in entries)


def test_overlay_holds_no_literal_signing_key():
    env = _overlay_environment()
    for key in SIGNING_KEYS:
        assert env[key] == "${" + key + ":-}"


def _run_blocks_booting_the_overlay():
    for name in WORKFLOWS:
        workflow = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
        for job_id, job in workflow["jobs"].items():
            for step in job.get("steps", []):
                run = step.get("run", "")
                if CI_OVERLAY in run and " up " in run:
                    yield f"{name}:{job_id}:{step.get('name')}", run


def test_every_job_booting_the_overlay_generates_its_own_keys():
    blocks = list(_run_blocks_booting_the_overlay())
    assert len(blocks) >= 3
    for where, run in blocks:
        for key in SIGNING_KEYS:
            assert f'{key}="$(openssl rand -hex 32)"' in run, f"{where} lacks a generated {key}"
        assert "export JWT_SECRET_KEY SESSION_SECRET" in run, where
