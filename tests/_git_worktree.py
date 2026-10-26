from __future__ import annotations

from pathlib import Path


def make_repo_with_worktrees(repo: Path, *worktrees: Path) -> None:
    git_dir = repo / ".git"
    (git_dir / "objects").mkdir(parents=True)
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    (git_dir / "config").write_text("[core]\n\trepositoryformatversion = 0\n")
    for worktree in worktrees:
        admin = git_dir / "worktrees" / worktree.name
        admin.mkdir(parents=True)
        (admin / "HEAD").write_text(f"ref: refs/heads/{worktree.name}\n")
        (admin / "commondir").write_text("../..\n")
        (admin / "gitdir").write_text(f"{worktree / '.git'}\n")
        worktree.mkdir(parents=True)
        (worktree / ".git").write_text(f"gitdir: {admin}\n")
