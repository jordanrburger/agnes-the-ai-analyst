from __future__ import annotations

from typing import Any

from scripts.ci import renumber_proven

BOT = 351592047
REPO = "keboola/agnes-the-ai-analyst"
H0, R1, R2, M1, M2 = (c * 40 for c in "abcde")


def push(before: str, after: str, *, actor_id: int = BOT, kind: str = "Bot", activity: str = "push") -> dict:
    return {"before": before, "after": after, "activity_type": activity, "actor": {"id": actor_id, "type": kind}}


def fake_api(files: dict[str, list[Any]], *, main_parent_status: str = "ahead", shards: str = "success") -> Any:
    pushes = [push(R1, R2), push(H0, R1), push("0" * 40, H0, actor_id=7, kind="User")]
    parents = {R2: [R1, M2], R1: [H0, M1]}

    def api(path: str) -> Any:
        if "/activity?" in path:
            return pushes
        if "/check-runs?" in path:
            return {"check_runs": [{"conclusion": "success", "id": 1}] if path.split("/")[-2].startswith(R1) else []}
        if path.endswith("/actions/jobs/1"):
            return {"run_id": 9, "run_attempt": 2}
        if path.endswith("/actions/runs/9"):
            return {"event": "pull_request"}
        if "/actions/runs/9/attempts/2/jobs" in path:
            return {
                "jobs": [{"name": "test-shard (1)", "conclusion": shards}, {"name": "guards", "conclusion": "success"}]
            }
        if "/commits/" in path:
            return {"parents": [{"sha": sha} for sha in parents[path.rsplit("/", 1)[1]]]}
        base, head = path.rsplit("/", 1)[1].split("...")
        if head == "main":
            return {"status": main_parent_status}
        listed = files.get(f"{base[:1]}..{head[:1]}", [])
        return {"files": [entry if isinstance(entry, dict) else {"filename": entry} for entry in listed]}

    return api


def test_a_chain_of_bot_merges_proves_every_head_back_to_the_approved_one(capsys: Any) -> None:
    files = {"e..c": ["migrations/HEAD", "src/a.py"], "e..b": ["src/a.py"], "d..b": ["migrations/HEAD"]}
    args = ["--repo", REPO, "--branch", "feature", "--head", R2, "--bot-id", str(BOT)]

    assert renumber_proven.main([*args, "--approved", H0, "--passed-check", "test"], api=fake_api(files)) == 0
    assert capsys.readouterr().out.strip() == R1
    assert renumber_proven.main([*args, "--passed-check", "test"], api=fake_api(files, shards="skipped")) == 1
    moved = {"filename": "src/b.py", "previous_filename": "src/a.py", "status": "renamed"}
    files_after_main_rename = {**files, "e..c": ["migrations/HEAD", "src/b.py"], "b..e": [moved]}
    assert renumber_proven.main(args, api=fake_api(files_after_main_rename)) == 0


def test_anything_beyond_a_bot_merge_of_main_is_not_proven(capsys: Any) -> None:
    args = ["--repo", REPO, "--branch", "feature", "--head", R2, "--bot-id", str(BOT), "--approved", H0]
    stray = {"e..c": ["migrations/HEAD", ".github/workflows/ci.yml"], "e..b": [".github/workflows/x.yml"]}

    assert renumber_proven.main(args, api=fake_api(stray)) == 1
    assert renumber_proven.main(args, api=fake_api({}, main_parent_status="diverged")) == 1
    assert renumber_proven.main([*args[:-1], R2], api=fake_api({})) == 1
    assert "ci.yml" in capsys.readouterr().err
    into_migrations = {"filename": "migrations/x.py", "previous_filename": "src/guard.py", "status": "renamed"}
    assert renumber_proven.main(args, api=fake_api({"e..c": [into_migrations]})) == 1
    assert "src/guard.py" in capsys.readouterr().err
    assert renumber_proven.bot_push_chain([push(R1, R2, actor_id=7, kind="User")], R2, BOT) == []
    assert renumber_proven.bot_push_chain([push(R1, R2, activity="force_push")], R2, BOT) == []
