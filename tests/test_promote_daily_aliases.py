"""Behavioural guard for the "Re-point :daily" step of promote-daily.yml.

`:daily` and its older name `:standard` must be carbon copies of the promoted
build. `docker buildx imagetools create` wraps a single-platform source in a
NEW manifest list unless told `--prefer-index=false`, which gives the alias a
different digest than the source — the step's own verification would then fail
every run, and the weekly prune would see the source version as alias-less.

The step's real shell body runs here against a stub `docker` that models that
registry behaviour, including a publish that keeps failing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "promote-daily.yml"
SOURCE_DIGEST = "sha256:" + "5" * 64

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("jq") is None,
    reason="needs bash and jq",
)

# A registry keyed by reference. `create` without --prefer-index=false stores a
# fresh index digest, exactly as buildx does for a single-manifest source.
STUB_DOCKER = r"""#!/usr/bin/env bash
set -u
state="$STUB_STATE"
[ "$1 $2" = "buildx imagetools" ] || { echo "unexpected: $*" >&2; exit 2; }
shift 2
key() { printf '%s' "$1" | tr '/:@' '___'; }
case "$1" in
  inspect)
    ref="$2"
    f="$state/$(key "$ref")"
    [ -f "$f" ] || { echo "not found: $ref" >&2; exit 1; }
    printf '{"mediaType":"application/vnd.docker.distribution.manifest.v2+json","digest":"%s"}\n' "$(cat "$f")"
    ;;
  create)
    shift
    carbon=0 dest="" src=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --prefer-index=false) carbon=1; shift ;;
        -t) dest="$2"; shift 2 ;;
        *) src="$1"; shift ;;
      esac
    done
    echo "$dest" >> "$state/creates"
    case " ${STUB_FAIL_DEST:-} " in *" $dest "*) echo "push failed: $dest" >&2; exit 1 ;; esac
    if [ "$carbon" = "1" ]; then
      printf '%s' "${src#*@}" > "$state/$(key "$dest")"
    else
      printf 'sha256:%064d' 1 > "$state/$(key "$dest")"
    fi
    ;;
  *) echo "unexpected subcommand: $1" >&2; exit 2 ;;
esac
"""


def _step_body() -> str:
    spec = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for step in spec["jobs"]["promote"]["steps"]:
        if step.get("name") == "Re-point :daily":
            return step["run"]
    raise AssertionError("no 'Re-point :daily' step in promote-daily.yml")


def _run(tmp_path: Path, *, ar_enabled: bool, fail_dest: str = "") -> tuple[subprocess.CompletedProcess, Path]:
    state = tmp_path / "registry"
    state.mkdir()
    (state / "ghcr.io_o_r_rapid").write_text(SOURCE_DIGEST)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB_DOCKER)
    docker.chmod(0o755)
    summary = tmp_path / "summary.md"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STUB_STATE": str(state),
        "STUB_FAIL_DEST": fail_dest,
        "SOURCE": "rapid",
        "DIGEST": SOURCE_DIGEST,
        "REPO_SLUG": "o/r",
        "AR_ENABLED": "true" if ar_enabled else "false",
        "AR_REPO": "eu-docker.pkg.dev/p/repo/agnes",
        "GH_TOKEN": "unused",
        "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "RETRY_BACKOFF_SECONDS": "0",
    }
    proc = subprocess.run(["bash", "-c", _step_body()], env=env, capture_output=True, text=True, check=False)
    return proc, state


def _digest(state: Path, ref: str) -> str:
    return (state / ref.replace("/", "_").replace(":", "_").replace("@", "_")).read_text()


def test_single_manifest_source_is_copied_verbatim_to_both_aliases(tmp_path: Path) -> None:
    proc, state = _run(tmp_path, ar_enabled=True)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    for ref in (
        "ghcr.io/o/r:daily",
        "ghcr.io/o/r:standard",
        "eu-docker.pkg.dev/p/repo/agnes:daily",
        "eu-docker.pkg.dev/p/repo/agnes:standard",
    ):
        assert _digest(state, ref) == SOURCE_DIGEST, f"{ref} is not a carbon copy of the source"
    summary = (tmp_path / "summary.md").read_text()
    assert "`daily`" in summary and "`standard`" in summary


def test_a_failed_publish_still_verifies_every_alias_before_failing(tmp_path: Path) -> None:
    proc, state = _run(tmp_path, ar_enabled=True, fail_dest="ghcr.io/o/r:standard")

    assert proc.returncode != 0
    # The alias after the failing one was still published and checked.
    assert _digest(state, "eu-docker.pkg.dev/p/repo/agnes:standard") == SOURCE_DIGEST
    assert "ghcr.io/o/r:standard is unresolved" in proc.stdout
    creates = (state / "creates").read_text().split()
    assert creates.count("ghcr.io/o/r:standard") == 3, "the failing publish was not retried"
    assert not (tmp_path / "summary.md").exists(), "a failed promotion must not report success"


def test_ghcr_only_when_the_mirror_is_disabled(tmp_path: Path) -> None:
    proc, state = _run(tmp_path, ar_enabled=False)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted((state / "creates").read_text().split()) == ["ghcr.io/o/r:daily", "ghcr.io/o/r:standard"]
