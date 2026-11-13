from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.ci.migration_auto_renumber import main as auto_main
from scripts.ci.migration_auto_renumber import prepare, refusal_reason
from scripts.dev.renumber_migration import conflicts_beyond_renumber, main

REVISION = '''"""{slug}

Revision ID: {rev}
Revises: {down}
"""

revision: str = "{rev}"
down_revision: str | None = {down_literal}


def upgrade() -> None:
    pass
'''


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=check)


def _add_revision(repo: Path, rev: str, down: str | None) -> None:
    slug = rev.split("_", 1)[1]
    down_literal = f'"{down}"' if down else "None"
    (repo / "migrations/versions" / f"{rev}.py").write_text(
        REVISION.format(slug=slug, rev=rev, down=down, down_literal=down_literal), encoding="utf-8"
    )
    (repo / "migrations/shipped" / rev).touch()
    (repo / "migrations/HEAD").write_text(rev + "\n", encoding="utf-8")


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "migrations/versions").mkdir(parents=True)
    (repo / "migrations/shipped").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _add_revision(repo, "0001_base", None)
    _add_revision(repo, "0002_tables", "0001_base")
    _commit(repo, "base")
    return repo


def _read(repo: Path, path: str) -> str:
    return (repo / path).read_text(encoding="utf-8")


def _push(repo: Path, branch: str) -> None:
    _git(repo, "update-ref", f"refs/remotes/origin/{branch}", branch)


def _repair(repo: Path, old_id: str) -> dict:
    return json.loads(_read(repo, f"migrations/renumbered/{old_id}.json"))


def _collide(repo: Path, theirs: str, parent: str) -> None:
    _git(repo, "checkout", "-q", "main")
    _add_revision(repo, theirs, parent)
    _commit(repo, theirs)
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "merge", "-q", "main", check=False)


def test_a_collision_conflicts_in_git_and_one_command_renumbers_the_branch(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "other")
    _add_revision(repo, "0003_mine", "0002_tables")
    _commit(repo, "an unrelated branch's revision of the same name")
    _push(repo, "other")
    _git(repo, "checkout", "-q", "-b", "feature", "main")
    _add_revision(repo, "0003_mine", "0002_tables")
    (repo / "notes.md").write_text("see 0003_mine, not 0003_mine_extra\n", encoding="utf-8")
    _commit(repo, "mine")
    _git(repo, "checkout", "-q", "main")
    _add_revision(repo, "0003_theirs", "0002_tables")
    _commit(repo, "theirs")
    _git(repo, "checkout", "-q", "feature")

    merge = _git(repo, "merge", "-q", "main", check=False)
    assert merge.returncode != 0
    assert "migrations/HEAD" in _git(repo, "diff", "--name-only", "--diff-filter=U").stdout

    assert main(["--base", "main", "--repo", str(repo)]) == 0

    assert _read(repo, "migrations/HEAD") == "0004_mine\n"
    assert not (repo / "migrations/versions/0003_mine.py").exists()
    renumbered = _read(repo, "migrations/versions/0004_mine.py")
    assert 'revision: str = "0004_mine"' in renumbered
    assert 'down_revision: str | None = "0003_theirs"' in renumbered
    assert "Revises: 0003_theirs" in renumbered
    assert (repo / "migrations/shipped/0004_mine").exists()
    assert not (repo / "migrations/shipped/0003_mine").exists()
    assert _git(repo, "show", "main:migrations/versions/0003_theirs.py").stdout == _read(
        repo, "migrations/versions/0003_theirs.py"
    )
    assert _read(repo, "notes.md") == "see 0004_mine, not 0003_mine_extra\n"
    assert not (repo / "migrations/renumbered").exists()


def test_a_pushed_revision_gets_a_boot_repair_and_a_second_renumber_moves_it_past_the_old_key(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0005_mine", "0002_tables")
    _commit(repo, "mine")
    _push(repo, "feature")
    _collide(repo, "0003_theirs", "0002_tables")

    assert main(["--base", "main", "--repo", str(repo)]) == 0

    assert _repair(repo, "0005_mine") == {"apply": ["0003_theirs"], "stamp": "0004_mine"}

    _commit(repo, "renumber")
    _push(repo, "feature")
    _collide(repo, "0004_more", "0003_theirs")

    assert main(["--base", "main", "--repo", str(repo)]) == 0

    assert _read(repo, "migrations/HEAD") == "0006_mine\n"
    assert _repair(repo, "0004_mine") == {"apply": ["0004_more"], "stamp": "0006_mine"}
    assert _repair(repo, "0005_mine") == {"apply": ["0003_theirs", "0004_more"], "stamp": "0006_mine"}


def test_a_chain_of_own_revisions_sharing_a_name_is_renumbered_in_order_once_the_base_is_merged(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_add_index", "0002_tables")
    _add_revision(repo, "0004_add_index", "0003_add_index")
    _commit(repo, "mine")
    _git(repo, "checkout", "-q", "main")
    _add_revision(repo, "0003_theirs", "0002_tables")
    _commit(repo, "theirs")
    _git(repo, "checkout", "-q", "feature")
    _push(repo, "feature")
    _git(repo, "commit", "-q", "--amend", "-m", "mine, rewritten after the push")

    assert main(["--base", "main", "--repo", str(repo)]) == 1
    assert _git(repo, "status", "--porcelain").stdout == ""

    _git(repo, "merge", "-q", "main", check=False)
    assert main(["--base", "main", "--repo", str(repo)]) == 0

    first = _read(repo, "migrations/versions/0005_add_index.py")
    second = _read(repo, "migrations/versions/0006_add_index.py")
    assert 'revision: str = "0005_add_index"' in first
    assert 'down_revision: str | None = "0003_theirs"' in first
    assert 'revision: str = "0006_add_index"' in second
    assert 'down_revision: str | None = "0005_add_index"' in second
    assert not (repo / "migrations/versions/0003_add_index.py").exists()
    assert not (repo / "migrations/versions/0004_add_index.py").exists()
    assert (repo / "migrations/shipped/0005_add_index").exists()
    assert (repo / "migrations/shipped/0006_add_index").exists()
    assert not (repo / "migrations/shipped/0004_add_index").exists()
    assert _repair(repo, "0003_add_index") == {"apply": ["0003_theirs"], "stamp": "0005_add_index"}
    assert _repair(repo, "0004_add_index") == {"apply": ["0003_theirs"], "stamp": "0006_add_index"}
    assert _read(repo, "migrations/HEAD") == "0006_add_index\n"


def test_a_branch_whose_own_revisions_fork_is_refused_untouched(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_left", "0002_tables")
    _add_revision(repo, "0003_right", "0002_tables")
    _commit(repo, "fork")
    before = _git(repo, "status", "--porcelain").stdout

    assert main(["--base", "main", "--repo", str(repo)]) == 1

    assert _git(repo, "status", "--porcelain").stdout == before
    assert (repo / "migrations/versions/0003_left.py").exists()


def test_a_pushed_repair_excludes_ancestors_applied_before_the_base_reordered_them(tmp_path):
    repo = _repo(tmp_path)
    _add_revision(repo, "0003_existing", "0002_tables")
    _add_revision(repo, "0004_shared", "0003_existing")
    _commit(repo, "shared chain")
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0005_mine", "0004_shared")
    _add_revision(repo, "0006_child", "0005_mine")
    _commit(repo, "published feature chain")
    _push(repo, "feature")
    _git(repo, "checkout", "-q", "main")
    _add_revision(repo, "0004_shared", "0002_tables")
    _add_revision(repo, "0003_existing", "0004_shared")
    _add_revision(repo, "0005_theirs", "0003_existing")
    _commit(repo, "reordered shared chain and new migration")
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "merge", "-q", "main", check=False)

    assert main(["--base", "main", "--repo", str(repo)]) == 0

    assert _repair(repo, "0005_mine") == {"apply": ["0005_theirs"], "stamp": "0006_mine"}
    assert _repair(repo, "0006_child") == {"apply": ["0005_theirs"], "stamp": "0007_child"}


def test_a_repair_follows_the_pushed_copy_and_is_withheld_when_its_lineage_changed(tmp_path, capsys):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    _add_revision(repo, "0004_edited", "0003_mine")
    _add_revision(repo, "0005_child", "0004_edited")
    _commit(repo, "mine")
    _push(repo, "feature")
    _collide(repo, "0003_theirs", "0002_tables")
    mine = repo / "migrations/versions/0003_mine.py"
    reformatted = mine.read_text(encoding="utf-8").replace('= "0002_tables"', '= "0003_theirs"')
    mine.write_text(reformatted.replace("def upgrade() -> None:", "\n\ndef upgrade()  ->  None:"), encoding="utf-8")
    edited = repo / "migrations/versions/0004_edited.py"
    edited.write_text(edited.read_text(encoding="utf-8") + "\n_COLUMNS = ['x']\n", encoding="utf-8")

    assert main(["--base", "main", "--repo", str(repo)]) == 0

    assert _repair(repo, "0003_mine") == {"apply": ["0003_theirs"], "stamp": "0004_mine"}
    assert not (repo / "migrations/renumbered/0004_edited.json").exists()
    assert not (repo / "migrations/renumbered/0005_child.json").exists()
    out = capsys.readouterr().out
    assert "0004_edited" in out and "0005_child" in out


def test_merge_refuses_a_conflict_outside_migrations_head_and_renumbers_one_that_only_touches_it(tmp_path):
    repo = _repo(tmp_path)
    (repo / "notes.md").write_text("base\n", encoding="utf-8")
    _commit(repo, "notes")
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    _commit(repo, "mine")
    _git(repo, "checkout", "-q", "-b", "edits-notes", "feature")
    (repo / "notes.md").write_text("feature\n", encoding="utf-8")
    _commit(repo, "feature notes")
    _git(repo, "checkout", "-q", "main")
    _add_revision(repo, "0003_theirs", "0002_tables")
    (repo / "notes.md").write_text("main\n", encoding="utf-8")
    _commit(repo, "theirs")

    assert conflicts_beyond_renumber(repo, "edits-notes", "main") == ["notes.md"]
    _git(repo, "checkout", "-q", "edits-notes")
    assert main(["--base", "main", "--merge", "--repo", str(repo)]) == 1
    assert _git(repo, "status", "--porcelain").stdout == ""

    assert conflicts_beyond_renumber(repo, "feature", "main") == []
    _git(repo, "checkout", "-q", "feature")
    assert main(["--base", "main", "--merge", "--repo", str(repo)]) == 0
    assert _read(repo, "migrations/HEAD") == "0004_mine\n"
    assert 'down_revision: str | None = "0003_theirs"' in _read(repo, "migrations/versions/0004_mine.py")
    assert _git(repo, "diff", "--name-only", "--diff-filter=U").stdout == ""


def _prepared(repo: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.com")
    head = _git(repo, "rev-parse", "feature").stdout.strip()
    _push(repo, "feature")
    _git(repo, "checkout", "-q", "main")
    _add_revision(repo, "0003_theirs", "0002_tables")
    _commit(repo, "theirs")
    base = _git(repo, "rev-parse", "main").stdout.strip()
    return prepare(repo, "feature", head, base)


def test_prepare_refuses_a_symlink_the_branch_added_and_writes_nothing_through_it(tmp_path, monkeypatch):
    outside = tmp_path / "outside.txt"
    outside.write_text("deploy 0003_mine now\n", encoding="utf-8")
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    (repo / "notes.md").symlink_to("../outside.txt")
    (repo / "migrations/shipped/0004_mine").symlink_to("../../.git/hooks/post-commit")
    _commit(repo, "mine")

    prepared = _prepared(repo, monkeypatch)

    assert prepared["status"] == "symlinks"
    assert prepared["symlinks"] == ["migrations/shipped/0004_mine", "notes.md"]
    assert "`notes.md`" in refusal_reason(prepared, None, "https://run")
    assert outside.read_text(encoding="utf-8") == "deploy 0003_mine now\n"
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert not (repo / ".git/hooks/post-commit").exists()


def test_prepare_refuses_a_symlink_retargeted_from_mains(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")
    _commit(repo, "main's link")
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    (repo / "AGENTS.md").unlink()
    (repo / "AGENTS.md").symlink_to("../outside.txt")
    _commit(repo, "mine")

    prepared = _prepared(repo, monkeypatch)

    assert prepared["status"] == "symlinks"
    assert prepared["symlinks"] == ["AGENTS.md"]


def test_prepare_renumbers_past_mains_own_symlink_even_when_the_branch_edited_the_file_it_points_at(
    tmp_path, monkeypatch
):
    repo = _repo(tmp_path)
    (repo / "CLAUDE.md").write_text("rules\n", encoding="utf-8")
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")
    _commit(repo, "main's link")
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    (repo / "CLAUDE.md").write_text("rules, see 0003_mine\n", encoding="utf-8")
    _commit(repo, "mine")

    prepared = _prepared(repo, monkeypatch)

    assert prepared["status"] == "ready"
    assert prepared["head"] == "0004_mine"
    assert _read(repo, "CLAUDE.md") == "rules, see 0004_mine\n"
    assert (repo / "AGENTS.md").is_symlink()
    assert _git(repo, "cat-file", "-p", f"{prepared['tree']}:AGENTS.md").stdout == "CLAUDE.md"


def _committed(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *flags: str
) -> tuple[str, str, Path, list[str]]:
    prepared = _prepared(repo, monkeypatch)
    assert prepared["status"] == "ready"
    _git(repo, "reset", "-q", "--hard")
    head = _git(repo, "rev-parse", "refs/remotes/origin/feature").stdout.strip()
    base = _git(repo, "rev-parse", "main").stdout.strip()
    out = tmp_path / "out"
    out.mkdir()
    (out / "prepared.json").write_text(json.dumps(prepared), encoding="utf-8")
    (out / "proof.json").write_text(json.dumps({"passed": True, "steps": []}), encoding="utf-8")
    options = {
        "--checkout": str(repo),
        "--branch": "feature",
        "--head-sha": head,
        "--base-sha": base,
        "--proof": str(out / "proof.json"),
        "--repo": "o/r",
        "--number": "0",
        "--run-url": "https://run",
        "--push-dir": str(tmp_path / "push"),
    }
    shared = [part for option in options.items() for part in option]
    assert auto_main(["commit", *shared, "--prepared", str(out / "prepared.json"), *flags]) == 0
    return head, base, tmp_path / "push", shared


def test_commit_holds_the_renumber_in_a_clean_repo_and_only_that_repo_pushes_it(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    _commit(repo, "mine")
    remote = tmp_path / "remote.git"
    _git(repo, "clone", "-q", "--bare", str(repo), str(remote))
    _git(repo, "remote", "add", "origin", str(remote))

    head, base, push_dir, shared = _committed(repo, tmp_path, monkeypatch, "--can-push")

    sha = json.loads((push_dir / "commit.json").read_text(encoding="utf-8"))["sha"]
    clean = push_dir / "repo.git"
    assert _git(clean, "rev-list", "--parents", "-n", "1", sha).stdout.split()[1:] == [head, base]
    assert not (clean / "hooks").exists()
    assert "[remote" not in _read(clean, "config")
    assert _git(remote, "rev-parse", "refs/heads/feature").stdout.strip() == head

    assert auto_main(["report", *shared, "--push-outcome", "skipped"]) == 1
    assert "could not mint" in capsys.readouterr().out
    assert auto_main(["report", *shared, "--push-outcome", "failure"]) == 1
    assert "rejected though the branch had not moved" in capsys.readouterr().out

    _git(clean, "push", "-q", str(remote), f"{sha}:refs/heads/feature")
    assert _git(remote, "rev-parse", "refs/heads/feature").stdout.strip() == sha
    assert auto_main(["report", *shared, "--push-outcome", "success"]) == 0
    assert f"pushed {sha[:9]} onto feature" in capsys.readouterr().out

    assert auto_main(["report", *shared, "--push-outcome", "failure"]) == 0
    assert "the branch moved before the push" in capsys.readouterr().out


def test_commit_without_a_credential_commits_nothing_and_says_so(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    _git(repo, "checkout", "-q", "-b", "feature")
    _add_revision(repo, "0003_mine", "0002_tables")
    _commit(repo, "mine")

    _, _, push_dir, _ = _committed(repo, tmp_path, monkeypatch)

    assert not (push_dir / "commit.json").exists()
    assert "no push credential" in capsys.readouterr().out


def test_only_the_final_push_step_receives_the_app_token_and_prove_saves_no_uv_cache():
    workflow = yaml.safe_load(Path(".github/workflows/migration-renumber.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["push"]["steps"]
    holding = lambda text: {step.get("id") for step in steps if text in json.dumps(step)}
    assert holding("secrets.MIGRATION_RENUMBER_APP_PRIVATE_KEY") == {"guard", "app-token"}
    assert holding("steps.app-token.outputs.token") == {"push"}
    order = [step.get("id") for step in steps]
    assert order.index("commit") < order.index("ready") < order.index("app-token") < order.index("push")
    assert not any("steps.commit.outputs" in json.dumps(step) for step in steps)
    assert not any("token" in step.get("with", {}) for step in steps)
    minted = {key: value for key, value in steps[order.index("app-token")]["with"].items() if "permission" in key}
    assert minted == {"permission-contents": "write", "permission-workflows": "write"}
    prove_uv = [step for step in workflow["jobs"]["prove"]["steps"] if "setup-uv" in step.get("uses", "")]
    assert [step["with"]["enable-cache"] for step in prove_uv] == [False]
