import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release-infra-module.sh"
MODULES_PATH = "infra/modules"
PRIMARY = f"{MODULES_PATH}/customer-instance"
SIBLING = f"{MODULES_PATH}/cloud-pg"


def git(repo, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def run_script(work, *args):
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=str(work),
        capture_output=True,
        text=True,
    )


@pytest.fixture
def origin(tmp_path):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "config", "user.name", "test")
    git(work, "config", "user.email", "test@example.com")
    primary = work / PRIMARY
    primary.mkdir(parents=True)
    (primary / "main.tf").write_text('variable "x" {}\n')
    sibling = work / SIBLING
    sibling.mkdir(parents=True)
    (sibling / "main.tf").write_text('variable "db" {}\n')
    (work / "README.md").write_text("not part of the module\n")
    (work / ".github").mkdir()
    (work / ".github" / "workflows.txt").write_text("also not part of the module\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "init")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "-q", "-u", "origin", "main")
    return remote, work


def published_paths(remote, tag):
    listing = git(remote, "ls-tree", "-r", "--name-only", f"{tag}^{{tree}}")
    return sorted(p for p in listing.stdout.splitlines() if p)


def test_published_tree_holds_every_module_at_its_original_path(origin):
    remote, work = origin
    assert run_script(work, "infra-v1.0.0").returncode == 0
    assert published_paths(remote, "infra-v1.0.0") == [
        f"{SIBLING}/main.tf",
        f"{PRIMARY}/main.tf",
    ]


def test_a_sibling_module_is_not_dropped_from_the_tag(origin):
    remote, work = origin
    run_script(work, "infra-v1.0.0")
    assert f"{SIBLING}/main.tf" in published_paths(remote, "infra-v1.0.0")


def test_the_published_commit_carries_a_stable_identity(origin):
    remote, work = origin
    run_script(work, "infra-v1.0.0")
    ident = git(remote, "log", "-1", "--format=%an <%ae>", "infra-v1.0.0").stdout.strip()
    assert ident == "agnes-release <agnes-release@users.noreply.github.com>"


def test_publishing_works_without_any_git_identity_configured(origin, tmp_path, monkeypatch):
    remote, work = origin
    git(work, "config", "--unset", "user.name")
    git(work, "config", "--unset", "user.email")
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    result = subprocess.run(
        ["bash", str(SCRIPT), "infra-v1.0.0"],
        cwd=str(work),
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "HOME": str(empty_home),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
        },
    )
    assert result.returncode == 0, result.stderr
    assert git(remote, "rev-parse", "-q", "--verify", "infra-v1.0.0").returncode == 0


def test_published_commit_keeps_its_source_as_parent(origin):
    remote, work = origin
    run_script(work, "infra-v1.0.0")
    source = git(work, "rev-parse", "origin/main").stdout.strip()
    parent = git(remote, "rev-parse", "infra-v1.0.0^").stdout.strip()
    assert parent == source


def test_republishing_an_identical_tree_is_a_no_op(origin):
    _, work = origin
    run_script(work, "infra-v1.0.0")
    again = run_script(work, "infra-v1.0.0")
    assert again.returncode == 0
    assert "nothing to do" in again.stdout


def test_a_tag_is_never_moved_to_a_different_module_tree(origin):
    remote, work = origin
    run_script(work, "infra-v1.0.0")
    before = git(remote, "rev-parse", "infra-v1.0.0").stdout.strip()
    (work / PRIMARY / "main.tf").write_text('variable "y" {}\n')
    git(work, "add", "-A")
    git(work, "commit", "-qm", "change the module")
    git(work, "push", "-q", "origin", "main")
    refused = run_script(work, "infra-v1.0.0")
    assert refused.returncode != 0
    assert "never move" in refused.stderr
    assert git(remote, "rev-parse", "infra-v1.0.0").stdout.strip() == before


def test_a_stale_local_tag_does_not_decide_what_is_published(origin):
    _, work = origin
    run_script(work, "infra-v1.0.0")
    git(work, "tag", "-f", "infra-v1.0.0", "main")
    again = run_script(work, "infra-v1.0.0")
    assert again.returncode == 0, again.stderr
    assert "nothing to do" in again.stdout


def test_dry_run_publishes_nothing(origin):
    remote, work = origin
    result = run_script(work, "infra-v1.0.0", "--dry-run")
    assert result.returncode == 0
    assert "dry run" in result.stdout
    assert git(remote, "tag", "-l").stdout.strip() == ""


def test_a_source_outside_main_is_refused(origin):
    remote, work = origin
    tree = git(work, "rev-parse", "origin/main^{tree}").stdout.strip()
    orphan = git(work, "commit-tree", tree, "-m", "never pushed").stdout.strip()
    result = run_script(work, "infra-v1.0.0", orphan)
    assert result.returncode != 0
    assert "not reachable from" in result.stderr
    assert git(remote, "tag", "-l").stdout.strip() == ""


@pytest.mark.parametrize("bad", ["v1.0.0", "infra-v1.0", "infra-1.0.0", "infra-vX.Y.Z"])
def test_a_tag_that_is_not_a_module_version_is_refused(origin, bad):
    _, work = origin
    result = run_script(work, bad)
    assert result.returncode != 0
    assert "infra-vX.Y.Z" in result.stderr
