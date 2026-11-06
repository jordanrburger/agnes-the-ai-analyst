"""The image tag list is assembled ONCE, and the push that consumes it retries.

`build-and-push` had the tag list inline on the push step. Pushing twice (see
below) would have meant two copies of it, and the day someone edits one copy
an image quietly loses its `dev-<slug>` tag — the VMs pinned to that floating
tag stop moving, and nothing is red. So the list moved into one step whose
output both attempts read, and these tests are what make that single source
trustworthy: the shell that builds it is driven here across every shape the
workflow can produce.

Why the push retries at all: GHCR has answered `unknown blob` on a fully
SUCCESSFUL build more than once (`09ce1cf3` on main; PR #2172 twice in a row
on a diff of two comment edits and two docs files). Every layer uploads, then
the registry rejects a blob it should already hold. The root cause is not
known and it is not reproducible on demand — other branches pushed fine in the
same minutes — so the retry is resilience, not a fix. What must stay true is
that it cannot launder a genuinely broken push into a green check, which is
the last test here.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml"

REQUIRED = ("GHCR_CHANNEL", "GHCR_VERSIONED", "GHCR_SHA")
OPTIONAL = (
    "GHCR_RAPID",
    "GHCR_DEV_SLUG",
    "GHCR_DEV_PREFIX_LATEST",
    "AR_CHANNEL",
    "AR_RAPID",
    "AR_VERSIONED",
    "AR_SHA",
    "AR_DEV_SLUG",
    "AR_DEV_PREFIX_LATEST",
)


@pytest.fixture(scope="module")
def job() -> dict:
    spec = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return spec["jobs"]["build-and-push"]


@pytest.fixture(scope="module")
def steps(job: dict) -> list[dict]:
    return job["steps"]


def _step(steps: list[dict], step_id: str) -> dict:
    for s in steps:
        if s.get("id") == step_id:
            return s
    raise AssertionError(f"no step with id={step_id!r} in build-and-push")


def _run_assembly(steps: list[dict], tmp_path: Path, **env: str) -> tuple[int, list[str]]:
    """Run the assembly step's real shell body and return (exit, tags)."""
    if not shutil.which("bash"):
        pytest.skip("bash unavailable")
    out = tmp_path / "gh_output"
    out.write_text("")
    full = {v: "" for v in REQUIRED + OPTIONAL}
    full.update(env)
    full["GITHUB_OUTPUT"] = str(out)
    proc = subprocess.run(
        ["bash", "-c", _step(steps, "tags")["run"]],
        env=full,
        capture_output=True,
        text=True,
        check=False,
    )
    body = out.read_text().splitlines()
    tags: list[str] = []
    if "list<<TAGS_EOF" in body:
        i = body.index("list<<TAGS_EOF") + 1
        while i < len(body) and body[i] != "TAGS_EOF":
            tags.append(body[i])
            i += 1
    return proc.returncode, tags


class TestTheListIsAssembledOnce:
    def test_both_push_attempts_read_the_same_output(self, steps: list[dict]) -> None:
        """The whole point. Two literal lists would drift; one output cannot."""
        first = _step(steps, "push")["with"]["tags"].strip()
        retry = _step(steps, "push_retry")["with"]["tags"].strip()
        assert first == retry == "${{ steps.tags.outputs.list }}", (
            "a push attempt no longer reads the assembled list — if the tags were "
            "inlined again, the two attempts can now disagree about what to publish"
        )

    def test_no_push_step_carries_an_inline_tag_list(self, steps: list[dict]) -> None:
        """Belt to the brace above: a second `tags:` holding real registry
        references would satisfy nothing here but re-create the drift."""
        for step_id in ("push", "push_retry"):
            tags = _step(steps, step_id)["with"]["tags"]
            assert "ghcr.io" not in tags and "pkg.dev" not in tags, (
                f"{step_id} names a registry inline again: {tags[:120]}"
            )


class TestTheAssembledListIsRight:
    def test_main_publishes_the_three_unconditional_tags(self, steps, tmp_path) -> None:
        rc, tags = _run_assembly(
            steps,
            tmp_path,
            GHCR_CHANNEL="ghcr.io/o/r:stable",
            GHCR_VERSIONED="ghcr.io/o/r:stable-2026.09.765",
            GHCR_SHA="ghcr.io/o/r:sha-abc1234",
        )
        assert rc == 0
        assert tags == [
            "ghcr.io/o/r:stable",
            "ghcr.io/o/r:stable-2026.09.765",
            "ghcr.io/o/r:sha-abc1234",
        ]

    def test_a_main_build_publishes_rapid_beside_stable(self, steps, tmp_path) -> None:
        """`rapid` is the delivery-channel name for the same build `stable`
        carries; an instance pinned to either must land on the same digest."""
        rc, tags = _run_assembly(
            steps,
            tmp_path,
            GHCR_CHANNEL="ghcr.io/o/r:stable",
            GHCR_RAPID="ghcr.io/o/r:rapid",
            GHCR_VERSIONED="ghcr.io/o/r:stable-2026.09.765",
            GHCR_SHA="ghcr.io/o/r:sha-abc1234",
            AR_CHANNEL="eu-docker.pkg.dev/p/repo/agnes:stable",
            AR_RAPID="eu-docker.pkg.dev/p/repo/agnes:rapid",
            AR_VERSIONED="eu-docker.pkg.dev/p/repo/agnes:stable-2026.09.765",
        )
        assert rc == 0
        assert "ghcr.io/o/r:rapid" in tags
        assert "eu-docker.pkg.dev/p/repo/agnes:rapid" in tags
        assert len(tags) == 7

    def test_a_dev_branch_adds_its_slug_and_prefix_alias(self, steps, tmp_path) -> None:
        """`dev-<slug>` and `dev-<prefix>-latest` are what a developer's VM
        pins to — the tags whose silent loss this suite exists to prevent."""
        rc, tags = _run_assembly(
            steps,
            tmp_path,
            GHCR_CHANNEL="ghcr.io/o/r:dev",
            GHCR_VERSIONED="ghcr.io/o/r:dev-2026.09.765",
            GHCR_SHA="ghcr.io/o/r:sha-1bf5bfb",
            GHCR_DEV_SLUG="ghcr.io/o/r:dev-my-branch",
            GHCR_DEV_PREFIX_LATEST="ghcr.io/o/r:dev-me-latest",
        )
        assert rc == 0
        assert "ghcr.io/o/r:dev-my-branch" in tags
        assert "ghcr.io/o/r:dev-me-latest" in tags
        assert len(tags) == 5

    def test_the_ar_mirror_tags_ride_along_when_configured(self, steps, tmp_path) -> None:
        rc, tags = _run_assembly(
            steps,
            tmp_path,
            GHCR_CHANNEL="ghcr.io/o/r:dev",
            GHCR_VERSIONED="ghcr.io/o/r:dev-2026.09.765",
            GHCR_SHA="ghcr.io/o/r:sha-deadbee",
            AR_CHANNEL="eu-docker.pkg.dev/p/repo/agnes:dev",
            AR_VERSIONED="eu-docker.pkg.dev/p/repo/agnes:dev-2026.09.765",
            AR_DEV_SLUG="eu-docker.pkg.dev/p/repo/agnes:dev-my-branch",
            AR_DEV_PREFIX_LATEST="eu-docker.pkg.dev/p/repo/agnes:dev-me-latest",
        )
        assert rc == 0
        assert tags[-4:] == [
            "eu-docker.pkg.dev/p/repo/agnes:dev",
            "eu-docker.pkg.dev/p/repo/agnes:dev-2026.09.765",
            "eu-docker.pkg.dev/p/repo/agnes:dev-my-branch",
            "eu-docker.pkg.dev/p/repo/agnes:dev-me-latest",
        ]

    def test_an_unset_optional_tag_is_dropped_not_passed_as_a_blank(self, steps, tmp_path) -> None:
        """The inline version relied on `docker/build-push-action` tolerating
        blank lines. Nothing should rely on that once we build the list."""
        rc, tags = _run_assembly(
            steps,
            tmp_path,
            GHCR_CHANNEL="ghcr.io/o/r:stable",
            GHCR_VERSIONED="ghcr.io/o/r:stable-2026.09.765",
            GHCR_SHA="ghcr.io/o/r:sha-abc1234",
        )
        assert rc == 0
        assert all(t.strip() for t in tags), f"a blank tag reached the list: {tags!r}"

    def test_a_version_tag_build_publishes_only_its_own_tag_in_each_registry(self, steps, tmp_path) -> None:
        rc, tags = _run_assembly(
            steps,
            tmp_path,
            GHCR_RELEASE="ghcr.io/o/r:v2026.42.0",
            GHCR_CHANNEL="ghcr.io/o/r:stable",
            GHCR_RAPID="ghcr.io/o/r:rapid",
            GHCR_VERSIONED="ghcr.io/o/r:v2026.42.0",
            GHCR_SHA="ghcr.io/o/r:sha-abc1234",
            AR_CHANNEL="eu-docker.pkg.dev/p/repo/agnes:stable",
            AR_VERSIONED="eu-docker.pkg.dev/p/repo/agnes:v2026.42.0",
        )
        assert rc == 0
        assert tags == ["ghcr.io/o/r:v2026.42.0", "eu-docker.pkg.dev/p/repo/agnes:v2026.42.0"]

    @pytest.mark.parametrize("missing", REQUIRED)
    def test_an_empty_required_tag_stops_the_push(self, steps, tmp_path, missing) -> None:
        """A tag that computed to a bare `repo:` would publish an image no
        consumer can find. Refusing is the only safe answer — and it must be
        the assembly step that refuses, before anything is pushed."""
        env = {
            "GHCR_CHANNEL": "ghcr.io/o/r:stable",
            "GHCR_VERSIONED": "ghcr.io/o/r:stable-2026.09.765",
            "GHCR_SHA": "ghcr.io/o/r:sha-abc1234",
        }
        env[missing] = "ghcr.io/o/r:"
        rc, _ = _run_assembly(steps, tmp_path, **env)
        assert rc != 0, f"an empty {missing} was accepted"


class TestTheRetryCannotLaunderARealFailure:
    def test_the_first_attempt_is_allowed_to_fail_and_the_second_is_gated_on_it(self, steps) -> None:
        first = _step(steps, "push")
        retry = _step(steps, "push_retry")
        assert first.get("continue-on-error") is True, (
            "without continue-on-error the job dies on the first attempt and the retry never runs"
        )
        assert retry["if"].strip() == ("steps.push.outcome == 'failure' && !startsWith(github.ref, 'refs/tags/v')"), (
            "the retry must fire ONLY after a failure, and never for a version image: the "
            "first push may have landed, and a second one could re-point the immutable tag"
        )
        assert "continue-on-error" not in retry, "a failing retry must fail the job"

    def test_a_double_failure_is_red(self, steps) -> None:
        """`continue-on-error` on the first attempt means the job's status no
        longer reflects it. Without this gate the job would report SUCCESS
        having published nothing — a worse failure than the flake, because it
        is silent."""
        gate = [s for s in steps if "outcome != 'success'" in str(s.get("if", ""))]
        assert gate, "no step fails the job when both push attempts fail"
        cond = gate[0]["if"]
        assert "steps.push.outcome == 'failure'" in cond
        assert "steps.push_retry.outcome != 'success'" in cond, (
            "gating on == 'failure' would let a SKIPPED or cancelled retry pass as success"
        )
        assert "exit 1" in gate[0]["run"]

    def test_the_gate_runs_after_both_attempts(self, steps) -> None:
        order = [s.get("id") or s.get("name") for s in steps]
        gate_name = "Fail if neither push attempt landed the image"
        assert order.index("push") < order.index("push_retry") < order.index(gate_name)


def test_both_push_attempts_are_configured_identically(steps: list[dict]) -> None:
    """A retry that pushes a DIFFERENT artifact than the first attempt is not
    a retry — it is a second, quieter release. Whatever the push is
    configured to produce (tags, build-args, action version, attestations),
    the two steps must agree, so that which attempt happened to land is
    invisible downstream."""
    first, retry = _step(steps, "push"), _step(steps, "push_retry")
    assert first["uses"] == retry["uses"], "the retry uses a different build-push-action version than the first attempt"
    assert first["with"] == retry["with"], (
        "the two push attempts would publish different artifacts; keep their "
        f"`with:` blocks identical (differing keys: "
        f"{sorted(set(first['with']) ^ set(retry['with'])) or 'same keys, different values'})"
    )


def test_the_assembly_step_precedes_the_pushes(steps: list[dict]) -> None:
    order = [s.get("id") for s in steps]
    assert order.index("tags") < order.index("push")


def test_the_docstring_claim_about_bash_is_actually_exercised(steps: list[dict]) -> None:
    """Guards the harness itself: if the assembly step stopped being shell
    (moved to an action, say), every test above would silently assert nothing
    about the real behaviour."""
    step = _step(steps, "tags")
    assert "run" in step and "uses" not in step
    assert "GITHUB_OUTPUT" in step["run"]
    body = textwrap.dedent(step["run"])
    assert "list<<TAGS_EOF" in body, "the output is no longer the heredoc the harness parses"


def test_a_version_tag_run_is_smoke_tested_never_cancelled_and_never_rolls_back() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert "!startsWith(github.ref, 'refs/tags/v')" in workflow["concurrency"]["cancel-in-progress"]
    jobs = workflow["jobs"]
    assert jobs["smoke-test"]["if"] == "github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/tags/v')"
    assert jobs["rollback-on-smoke-fail"]["if"].endswith("&& github.ref == 'refs/heads/main'")
    assert jobs["e2e-bind-mount"]["if"] == "github.ref == 'refs/heads/main'"
    steps = jobs["build-and-push"]["steps"]
    mirror = next(s for s in steps if s.get("id") == "armirror")
    assert "if" not in mirror
    ids = [s.get("id") for s in steps]
    assert steps[ids.index("immutable")]["if"] == "${{ startsWith(github.ref, 'refs/tags/v') }}"
    assert (
        ids.index("armirror")
        < ids.index("gcp_auth")
        < ids.index("sandbox_base")
        < ids.index("immutable")
        < ids.index("push")
    )
    base = _step(steps, "sandbox_base")
    assert base["if"] == "steps.armirror.outputs.enabled == 'true'"
    assert base.get("continue-on-error", False) is False


@pytest.fixture
def sandbox_base_registry(tmp_path, monkeypatch, request):
    registry = "europe-west1-docker.pkg.dev/build-project/upstream"
    documents = {}
    children = {}
    for architecture in ("amd64", "arm64"):
        config = json.dumps(
            {"os": "linux", "architecture": "arm64" if getattr(request, "param", False) else architecture}
        ).encode()
        config_digest = "sha256:" + hashlib.sha256(config).hexdigest()
        manifest = json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "config": {"digest": config_digest},
                "layers": [],
            }
        ).encode()
        child_digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
        reference = registry + "/python@" + child_digest
        documents["manifest", reference] = manifest
        documents["config", reference] = config
        children[architecture] = child_digest
    index = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": [
                {"digest": digest, "platform": {"os": "linux", "architecture": architecture}}
                for architecture, digest in children.items()
            ],
        }
    ).encode()
    digest = "sha256:" + hashlib.sha256(index).hexdigest()
    target = registry + "/python:3.13-slim-" + digest[7:19]
    source = "europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream/python@" + digest
    documents["manifest", source] = index
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "ARG AGNES_SANDBOX_BASE_IMAGE=" + target + "@" + digest + "\nFROM ${AGNES_SANDBOX_BASE_IMAGE}\n"
    )
    state = {
        "documents": documents,
        "children": children,
        "index": index,
        "target": target,
        "source": source,
        "digest": digest,
        "registry": registry,
        "dockerfile": dockerfile,
        "calls": [],
        "missing": b"MANIFEST_UNKNOWN: requested manifest not found",
        "bad_copy": False,
    }

    def run(argv, **kwargs):
        state["calls"].append(argv)
        if argv[0:2] == ["crane", "copy"]:
            assert argv[-2:] == [source, target]
            documents["manifest", target] = b"{}" if state["bad_copy"] else index
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        verb, reference = argv[1:]
        body = documents.get((verb, reference))
        if body is None:
            return subprocess.CompletedProcess(argv, 1, b"", state["missing"])
        return subprocess.CompletedProcess(argv, 0, body + b"\n", b"")

    monkeypatch.setattr(subprocess, "run", run)
    return state


@pytest.mark.parametrize("present", [True, False])
@pytest.mark.parametrize("verify_only", [False, True])
def test_sandbox_base_mirror_verifies_existing_or_copies_missing(sandbox_base_registry, present, verify_only):
    from scripts.ci import mirror_sandbox_base

    state = sandbox_base_registry
    if present:
        state["documents"]["manifest", state["target"]] = state["index"]
    if verify_only and not present:
        with pytest.raises(ValueError, match="could not be verified"):
            mirror_sandbox_base.mirror(state["dockerfile"], verify_only=True)
        assert not any(call[1] == "copy" for call in state["calls"])
        return
    result = mirror_sandbox_base.mirror(
        state["dockerfile"], None if verify_only else state["registry"], verify_only=verify_only
    )
    assert result == {
        "base": state["target"] + "@" + state["digest"],
        "copied": not present,
        "children": state["children"],
    }
    assert sum(call[1] == "copy" for call in state["calls"]) == int(not present)
    for child in state["children"].values():
        reference = state["registry"] + "/python@" + child
        assert ["crane", "manifest", reference] in state["calls"]
        assert ["crane", "config", reference] in state["calls"]


@pytest.mark.parametrize(
    "failure",
    [
        b"UNAUTHORIZED: HTTP 401",
        b"DENIED: HTTP 403",
        b"connection reset by peer",
        b"MANIFEST_UNKNOWN: denied: authentication required",
        b"MANIFEST_UNKNOWN: missing; UNKNOWN: backend unavailable",
        b"MANIFEST_UNKNOWN: missing; context deadline exceeded",
    ],
)
def test_sandbox_base_mirror_refuses_ambiguous_presence_before_copy(sandbox_base_registry, failure):
    from scripts.ci import mirror_sandbox_base

    state = sandbox_base_registry
    state["missing"] = failure
    with pytest.raises(ValueError, match="registry metadata"):
        mirror_sandbox_base.mirror(state["dockerfile"], state["registry"])
    assert state["calls"] == [["crane", "manifest", state["target"]]]


@pytest.mark.parametrize("corruption", ["index", "child", "config", "after-copy"])
def test_sandbox_base_mirror_refuses_unverified_registry_content(sandbox_base_registry, corruption):
    from scripts.ci import mirror_sandbox_base

    state = sandbox_base_registry
    if corruption == "after-copy":
        state["bad_copy"] = True
    else:
        state["documents"]["manifest", state["target"]] = state["index"]
        if corruption == "index":
            state["documents"]["manifest", state["target"]] = b"{}"
        else:
            verb = "manifest" if corruption == "child" else "config"
            state["documents"][verb, state["registry"] + "/python@" + state["children"]["amd64"]] = b"{}"
    with pytest.raises(ValueError, match="digest"):
        mirror_sandbox_base.mirror(state["dockerfile"], state["registry"])
    assert sum(call[1] == "copy" for call in state["calls"]) == int(corruption == "after-copy")


def test_sandbox_base_mirror_refuses_another_registry_before_io(sandbox_base_registry):
    from scripts.ci import mirror_sandbox_base

    state = sandbox_base_registry
    with pytest.raises(ValueError, match="configured registry"):
        mirror_sandbox_base.mirror(state["dockerfile"], "europe-west1-docker.pkg.dev/other-project/upstream")
    assert state["calls"] == []


@pytest.mark.parametrize("sandbox_base_registry", [True], indirect=True, ids=["physical-architecture-mismatch"])
def test_sandbox_base_mirror_checks_physical_child_architecture(sandbox_base_registry):
    from scripts.ci import mirror_sandbox_base

    state = sandbox_base_registry
    with pytest.raises(ValueError, match="architecture differs"):
        mirror_sandbox_base.mirror(state["dockerfile"], state["registry"])
    assert sum(call[1] == "copy" for call in state["calls"]) == 1


@pytest.mark.parametrize(
    "filename,job_name",
    [("e2e-docker.yml", "e2e-fake-agent"), ("e2e-docker.yml", "e2e-real-llm"), ("native-runtime-release.yml", "build")],
)
def test_private_base_read_credentials_require_a_trusted_manual_main_run(filename, job_name):
    workflow = yaml.safe_load((WORKFLOW.parent / filename).read_text())
    job = workflow["jobs"][job_name]
    assert (
        job["if"]
        == "github.event_name == 'workflow_dispatch' && github.repository == 'keboola/agnes-the-ai-analyst' && github.ref == 'refs/heads/main'"
    )
    assert job["permissions"]["id-token"] == "write"
    assert job["permissions"]["contents"] == "read"
    checkout = next(step for step in job["steps"] if str(step.get("uses", "")).startswith("actions/checkout@"))
    assert checkout.get("with", {}).get("ref") in (None, "${{ github.sha }}")
    assert checkout.get("with", {}).get("repository") in (None, "keboola/agnes-the-ai-analyst")
