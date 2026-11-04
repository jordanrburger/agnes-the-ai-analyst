from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MODULE = REPO / "infra/modules/customer-instance"
MAIN_TF = MODULE / "main.tf"
TPL = MODULE / "startup-script.sh.tpl"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _startup_template_vars import BASE_VARS
from _tf_template import render_template

KEY_VARS = ("AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY", "AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY")
EMPTY_KEY_MARKER = "is empty — its Artifacts secret had no readable version at boot"


def _vm_depends_on() -> str:
    body = MAIN_TF.read_text()
    start = body.index('resource "google_compute_instance" "vm"')
    block = re.search(r"\n  depends_on = \[(.*?)\n  \]", body[start:], re.DOTALL)
    assert block, "google_compute_instance.vm depends_on block not found"
    return block.group(1)


@pytest.mark.parametrize(
    "dependency",
    [
        "google_secret_manager_secret_version.artifacts_access_key",
        "google_secret_manager_secret_version.artifacts_secret_key",
        "google_storage_bucket_iam_member.vm_artifacts_bucket",
    ],
)
def test_vm_waits_for_its_artifacts_secrets_and_bucket_grant(dependency):
    assert dependency in _vm_depends_on()


def _render(**overrides) -> str:
    variables = dict(BASE_VARS)
    variables.update(
        artifacts_host="hub.example.com",
        artifacts_bucket="agnes-acme-artifacts-0a1b2c3d",
        artifacts_prefix="agnes/artifacts/prod",
        enable_datadog=False,
        datadog_api_key_secret="",
        datadog_agent_version="",
        datadog_files_b64={},
        otel_collector_enabled=False,
        otel_collector_config_b64="",
        otel_collector_version="",
        otel_collector_deb_sha256="",
        otel_collector_token_secret="",
    )
    variables["runtime_secret_env"] = {
        "agnes-acme-artifacts-access-key": KEY_VARS[0],
        "agnes-acme-artifacts-secret-key": KEY_VARS[1],
    }
    variables.update(overrides)
    return render_template(TPL.read_text(), variables)


def _empty_key_check(rendered: str) -> str:
    m = re.search(r"^for artifacts_key_var in .*?^done$", rendered, re.DOTALL | re.MULTILINE)
    assert m, "the empty-artifacts-key check was not rendered"
    return m.group(0)


def test_empty_artifacts_key_is_reported_not_swallowed():
    script = f'set -euo pipefail\n{KEY_VARS[0]}=""\n{KEY_VARS[1]}="present"\n{_empty_key_check(_render())}\n'
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert f"WARNING: {KEY_VARS[0]} {EMPTY_KEY_MARKER}" in result.stderr
    assert KEY_VARS[1] not in result.stderr


def test_populated_artifacts_keys_are_silent():
    script = f'set -euo pipefail\n{KEY_VARS[0]}="a"\n{KEY_VARS[1]}="b"\n{_empty_key_check(_render())}\n'
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert result.stderr == ""


@pytest.mark.parametrize(
    "overrides",
    [{"artifacts_host": ""}, {"artifacts_store_backend": "gcs"}],
)
def test_check_is_absent_when_the_vm_holds_no_artifacts_keys(overrides):
    assert EMPTY_KEY_MARKER not in _render(**overrides)
