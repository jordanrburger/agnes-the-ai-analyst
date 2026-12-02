"""Which collector gets the container logs, and what is stripped on the way out.

`tests/test_datadog_module_files.py` asserts the SHAPE of the rendered
datadog.yaml. This file covers the two things that shape cannot express: how
`container_logs_destination` resolves against the two permit switches, and
whether the redaction rules actually redact.

The masking tests run each pattern in BOTH directions on purpose. A rule that
fails to match is a leak; a rule that over-matches is silent data loss, which
is the worse of the two because nothing ever reports it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _tf_template import render_template  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
MODULE = REPO / "infra/modules/customer-instance"
MAIN_TF = (MODULE / "main.tf").read_text()


# --------------------------------------------------------------------------
# The destination selector
# --------------------------------------------------------------------------


def _resolver_locals() -> str:
    """The three resolver locals, verbatim from main.tf."""
    start = MAIN_TF.index("  container_logs_destination = (")
    end = MAIN_TF.index("\n\n", MAIN_TF.index("datadog_logs_active", start))
    return MAIN_TF[start:end]


_TERRAFORM = shutil.which("terraform") or shutil.which("tofu")

# destination, enable_datadog, enable_gcp_logging -> resolved
_TRUTH_TABLE = [
    # The auto branch. "auto" must behave exactly like "" — it is only an
    # explicit spelling, and it is deliberately absent from the contains()
    # list, which is subtle enough to be worth proving rather than reading.
    *[
        (dest, dd, gl, expected)
        for dest in ("", "auto")
        for dd, gl, expected in [
            (True, True, "datadog"),
            (True, False, "datadog"),
            (False, True, "cloud_logging"),
            (False, False, "none"),
        ]
    ],
    # An explicit value wins over the derivation in every combination.
    *[
        (dest, dd, gl, dest)
        for dest in ("cloud_logging", "datadog", "none")
        for dd in (True, False)
        for gl in (True, False)
    ],
]


@pytest.fixture(scope="module")
def evaluate_resolver(tmp_path_factory):
    """Evaluate the REAL locals with the REAL Terraform.

    Every other assertion in this file about the resolver reads `.tf` source
    text, which cannot distinguish a correct expression from a wrong one that
    happens to contain the same fragments. This lifts the locals verbatim into
    a standalone provider-less module — so `init` is instant and offline — and
    asks Terraform itself what they evaluate to.
    """
    if _TERRAFORM is None:
        pytest.skip("neither terraform nor tofu is on PATH")
    d = tmp_path_factory.mktemp("resolver")
    (d / "main.tf").write_text(
        'variable "container_logs_destination" { type = string }\n'
        'variable "enable_datadog" { type = bool }\n'
        'variable "enable_gcp_logging" { type = bool }\n\n'
        "locals {\n" + _resolver_locals() + "\n}\n"
    )
    subprocess.run(
        [_TERRAFORM, "init", "-input=false", "-no-color"],
        cwd=d,
        check=True,
        capture_output=True,
        text=True,
    )

    def _evaluate(destination: str, enable_datadog: bool, enable_gcp_logging: bool) -> tuple[str, bool, bool]:
        # One expression, not three lines: with a piped (non-TTY) stdin
        # `terraform console` evaluates only the first thing it is given.
        proc = subprocess.run(
            [
                _TERRAFORM,
                "console",
                "-no-color",
                f"-var=container_logs_destination={destination}",
                f"-var=enable_datadog={str(enable_datadog).lower()}",
                f"-var=enable_gcp_logging={str(enable_gcp_logging).lower()}",
            ],
            cwd=d,
            input=("[local.container_logs_destination, local.cloud_logging_logs_active, local.datadog_logs_active]\n"),
            check=True,
            capture_output=True,
            text=True,
        )
        values = [
            line.strip().rstrip(",").strip('"')
            for line in proc.stdout.splitlines()
            if line.strip() not in ("", "[", "]")
        ]
        assert len(values) == 3, f"unexpected console output: {proc.stdout!r}"
        return values[0], values[1] == "true", values[2] == "true"

    return _evaluate


@pytest.mark.parametrize(
    "destination, enable_datadog, enable_gcp_logging, expected",
    _TRUTH_TABLE,
    ids=lambda v: str(v),
)
def test_the_resolver_truth_table(
    evaluate_resolver, destination: str, enable_datadog: bool, enable_gcp_logging: bool, expected: str
):
    resolved, cloud_logging_active, datadog_active = evaluate_resolver(destination, enable_datadog, enable_gcp_logging)
    assert resolved == expected
    # Exactly one destination is ever active — the invariant the whole design
    # rests on, since Docker allows one log driver per container.
    assert cloud_logging_active == (expected == "cloud_logging")
    assert datadog_active == (expected == "datadog")
    assert not (cloud_logging_active and datadog_active)


# --------------------------------------------------------------------------
# What the destination does to the log driver
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Redaction
# --------------------------------------------------------------------------


def _processing_rules() -> dict[str, dict]:
    rendered = render_template(
        (MODULE / "files/datadog/datadog.yaml.tpl").read_text(),
        {"site": "datadoghq.com", "env": "p", "tags": ["app:agnes"], "enable_logs": True},
    )
    doc = yaml.safe_load(rendered.replace("@@DD_API_KEY@@", "x"))
    return {r["name"]: r for r in doc["logs_config"]["processing_rules"]}


# One line that must lose its secret, per rule. The label around the value is
# asserted to SURVIVE where the rule captures it — a mask that eats the
# context makes the log line useless for the incident it was kept for.
LEAKS = {
    "mask_url_credentials": (
        "connect failed: postgresql+psycopg://agnes:hunter2swordfish@postgres:5432/agnes",
        "hunter2swordfish",
        "postgres:5432/agnes",
    ),
    "mask_authorization_values": (
        'upstream 401 {"Authorization": "Bearer abcdEFGH1234ijklMNOP"}',
        "abcdEFGH1234ijklMNOP",
        "Authorization",
    ),
    "mask_known_key_shapes": (
        "anthropic call failed key=sk-ant-api03-AAAABBBBCCCCDDDDEEEE",
        "sk-ant-api03-AAAABBBBCCCCDDDDEEEE",
        "anthropic call failed",
    ),
    "mask_jwt": (
        "session token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NX0.dBjftJeZ4CVPmB92K27u rejected",
        "eyJhbGciOiJIUzI1NiJ9",
        "rejected",
    ),
}

# Ordinary production lines. None of them may be touched by any rule.
BENIGN = (
    "GET /api/data/orders 200 in 14ms",
    "rebuild finished: 12 views over 4 sources",
    "llm_generation provider=anthropic model=claude-opus-5 input_tokens=812",
    "user=analyst@example.com opened session s_42",
    "https://agnes.example.com/api/health returned 200",
    "egress ALLOW api.example.com:443 — host allowlist",
)


def test_every_rule_in_the_template_is_covered_by_a_leak_fixture():
    """A rule added without a fixture would ship unverified."""
    assert set(_processing_rules()) == set(LEAKS)


@pytest.mark.parametrize("name", sorted(LEAKS))
def test_each_rule_is_re2_safe(name: str):
    """The agent compiles these with Go's RE2: no lookarounds, no
    backreferences. Python's `re` accepts them, so an unusable pattern would
    otherwise reach a VM and be dropped there in silence."""
    pattern = _processing_rules()[name]["pattern"]
    for unsupported in ("(?=", "(?!", "(?<=", "(?<!"):
        assert unsupported not in pattern, f"{name}: RE2 has no {unsupported}"
    assert not re.search(r"\\[1-9]", pattern), f"{name}: RE2 has no backreferences"
    re.compile(pattern)


@pytest.mark.parametrize("name", sorted(LEAKS))
def test_each_rule_masks_its_secret_and_keeps_the_context(name: str):
    rule = _processing_rules()[name]
    line, secret, context = LEAKS[name]
    masked = re.sub(rule["pattern"], rule["replace_placeholder"].replace("$1", r"\1"), line)
    assert secret not in masked, f"{name} did not mask {secret!r}"
    assert context in masked, f"{name} ate the context that makes the line useful"


@pytest.mark.parametrize("name", sorted(LEAKS))
@pytest.mark.parametrize("line", BENIGN)
def test_no_rule_touches_an_ordinary_log_line(name: str, line: str):
    rule = _processing_rules()[name]
    masked = re.sub(rule["pattern"], rule["replace_placeholder"].replace("$1", r"\1"), line)
    assert masked == line, f"{name} over-matched: {line!r} -> {masked!r}"


# Shapes a single per-rule fixture does not reach. Each entry found a real gap
# in review, so they are pinned separately rather than folded into LEAKS.
EXTRA_LEAKS = [
    pytest.param(
        "mask_authorization_values",
        "upstream 401 authorization=Basic QWxhZGRpbjpvcGVuIHNlc2FtZQ",
        "QWxhZGRpbjpvcGVuIHNlc2FtZQ",
        id="basic-auth",
    ),
    pytest.param(
        "mask_authorization_values",
        "jira 403 Authorization: Token abcdEFGH1234ijklMNOP",
        "abcdEFGH1234ijklMNOP",
        id="token-scheme",
    ),
    pytest.param(
        "mask_authorization_values",
        'X-StorageApi-Token: "abcdEFGH1234ijklMNOP"',
        "abcdEFGH1234ijklMNOP",
        id="bare-value-no-scheme",
    ),
    pytest.param(
        "mask_url_credentials",
        "redis connect failed: redis://:hunter2swordfish@cache:6379/0",
        "hunter2swordfish",
        id="empty-username-dsn",
    ),
    pytest.param(
        "mask_authorization_values",
        "upstream 401 headers={'Authorization': 'Bearer abcdEFGH1234ijklMNOP'}",
        "abcdEFGH1234ijklMNOP",
        id="python-dict-repr-single-quotes",
    ),
    pytest.param(
        "mask_known_key_shapes",
        "openai call failed key=sk-proj-AbCdEfGh1234IjKlMnOp5678QrSt",
        "sk-proj-AbCdEfGh1234IjKlMnOp5678QrSt",
        id="project-scoped-openai-key",
    ),
    pytest.param(
        "mask_known_key_shapes",
        "anthropic call failed key=sk-ant-api03-AAAABBBBCCCCDDDDEEEE",
        "sk-ant-api03-AAAABBBBCCCCDDDDEEEE",
        id="anthropic-key-after-branch-collapse",
    ),
]


@pytest.mark.parametrize("rule_name, line, secret", EXTRA_LEAKS)
def test_the_rules_cover_the_credential_shapes_this_stack_actually_emits(rule_name: str, line: str, secret: str):
    """`Authorization: Basic <base64>` is the one that mattered: this stack
    speaks Basic in the Jira connector, the MCP client, the marketplace git
    router's PAT header and the PAT resolver. With `bearer` as the only
    recognised scheme the whole header passed through unmasked, because once
    that branch failed the value class had to match from `Basic` and the space
    after it is not in the class.

    The single-quote case is the same class of near-miss: Python's dict repr
    writes {'Authorization': '...'}, so a rule that only accepted double quotes
    missed every header logged through a repr — which is most of them. And a
    key class of `[A-Za-z0-9]` stops at the second hyphen of a project-scoped
    `sk-proj-` key, leaving it in the clear."""
    rule = _processing_rules()[rule_name]
    masked = re.sub(rule["pattern"], rule["replace_placeholder"].replace("$1", r"\1"), line)
    assert secret not in masked, f"{rule_name} left {secret!r} in the clear"


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param({}, id="empty-payload"),
        pytest.param({"a": 1}, id="one-claim"),
        pytest.param({"sub": "1234567890", "name": "analyst", "iat": 1516239022}, id="typical"),
    ],
)
def test_the_jwt_rule_masks_small_payloads_too(claims: dict):
    """A JWT's middle segment is only as long as its claims: `{}` base64s to
    `e30`, three characters. A bound tuned to a typical payload would let
    exactly the smallest tokens through — the failure mode a spot-check with
    one realistic token never surfaces."""
    import base64
    import json

    def seg(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode().rstrip("=")

    token = f"{seg({'alg': 'HS256', 'typ': 'JWT'})}.{seg(claims)}.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    rule = _processing_rules()["mask_jwt"]
    masked = re.sub(
        rule["pattern"], rule["replace_placeholder"].replace("$1", r"\1"), f"auth rejected token {token} from peer"
    )
    assert token not in masked, f"unmasked JWT with {len(seg(claims))}-char payload"
    assert "auth rejected token" in masked


def test_chat_sandboxes_are_excluded_from_log_collection_and_other_containers_are_not():
    from app.chat.docker_provider import container_name

    rendered = render_template(
        (MODULE / "files/datadog/datadog.yaml.tpl").read_text(),
        {"site": "datadoghq.com", "env": "p", "tags": ["app:agnes"], "enable_logs": True},
    )
    filters = yaml.safe_load(rendered.replace("@@DD_API_KEY@@", "x"))["container_exclude_logs"]
    patterns = [f.removeprefix("name:") for f in filters]

    def excluded(name: str) -> bool:
        return any(re.search(pattern, name) for pattern in patterns)

    assert excluded(container_name("chat_ace7fd124eff")), "sandbox frames carry chat content and must not leave the VM"
    for name in ("agnes-app-1", "agnes-migrate-1", "agnes-apps-runner-1", "agnes-kai-agent-1", "agnes-caddy-1"):
        assert not excluded(name), f"{name} lost its logs"


def test_no_compose_file_sets_an_autodiscovery_log_label():
    """An integration-level `com.datadoghq.ad.logs` config COMPLETELY overrides
    the global processing_rules for that container — i.e. it would un-redact
    it. If one is ever needed, the masking rules have to move onto it."""
    offenders = [p.name for p in sorted(REPO.glob("docker-compose*.yml")) if "com.datadoghq.ad.logs" in p.read_text()]
    assert not offenders, (
        f"{offenders} set com.datadoghq.ad.logs, which drops the global redaction rules for those containers"
    )


def _openmetrics_instances(service: dict) -> list[dict]:
    raw = (service.get("labels") or {}).get("com.datadoghq.ad.checks")
    assert raw, "no com.datadoghq.ad.checks label"
    instances = json.loads(raw)["openmetrics"]["instances"]
    assert isinstance(instances, list) and instances, "the check has no instance"
    return instances


_COMPOSE_SERVICES = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]


@pytest.mark.parametrize(
    "name", sorted(n for n, s in _COMPOSE_SERVICES.items() if "app.main" in str(s.get("command", "")))
)
def test_every_service_serving_metrics_is_scraped_with_an_allowlist(name: str):
    for instance in _openmetrics_instances(_COMPOSE_SERVICES[name]):
        assert instance["openmetrics_endpoint"] == "http://%%host_agnes_default%%:8000/metrics"
        assert instance["namespace"] == "agnes"
        assert instance["rename_labels"] == {"role": "process_role"}
        metrics = instance["metrics"]
        assert metrics and all(isinstance(m, dict) and len(m) == 1 for m in metrics), metrics
        names = [name for m in metrics for name in m]
        assert all(re.fullmatch(r"agnes_[a-z0-9_]+", n) for n in names), names
