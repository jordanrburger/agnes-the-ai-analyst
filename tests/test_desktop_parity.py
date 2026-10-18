from __future__ import annotations

from pathlib import Path

from scripts.dev import desktop_parity as dp

FRAGMENT = """### Added

- **Topics with an agent.** Keep several topics next to the main conversation.
"""

FRAGMENT_EDITED = FRAGMENT + "- A topic can be renamed.\n"

TOPICS_DOC = """---
title: Topics with an agent
requires: agent_topics
---

Body.
"""


def _write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _commit(git: dp.Git, message: str) -> str:
    git.run("add", "-A")
    git.run("commit", "-q", "-m", message)
    return git.run("rev-parse", "HEAD").strip()


def _repo(root: Path) -> dp.Git:
    git = dp.Git(root)
    git.run("init", "-q", "-b", "main")
    git.run("config", "user.email", "parity@example.com")
    git.run("config", "user.name", "Parity")
    git.run("config", "commit.gpgsign", "false")
    return git


def _ledger(baseline: str) -> dict:
    return {
        "version": 1,
        "reviewed_through_sha": baseline,
        "features": [
            {
                "id": "agents.topics",
                "title": "Topics",
                "current": "native",
                "intent": "native",
                "sources": {"docs": ["agent-topics"], "switches": ["agent_topics"]},
                "evidence": "test",
            }
        ],
        "gaps": [],
    }


def test_first_parent_range_recovers_a_fragment_the_release_cut_deleted(tmp_path):
    git = _repo(tmp_path)
    _write(tmp_path, "pyproject.toml", 'version = "1.0.0"\n')
    baseline = _commit(git, "base")
    git.run("checkout", "-q", "-b", "feat/topics")
    _write(tmp_path, "changelog.d/agent-topics.md", FRAGMENT)
    _write(tmp_path, "app/user_docs/agent-topics.md", TOPICS_DOC)
    _commit(git, "topics")
    _write(tmp_path, "changelog.d/agent-topics.md", FRAGMENT_EDITED)
    _commit(git, "rename")
    git.run("checkout", "-q", "main")
    git.run("merge", "-q", "--no-ff", "-m", "Merge pull request #12 from org/feat/topics", "feat/topics")
    (tmp_path / "changelog.d/agent-topics.md").unlink()
    _write(tmp_path, "CHANGELOG.md", "## [1.1.0]\n\n### Added\n\n" + FRAGMENT_EDITED.split("\n", 2)[2])
    _write(tmp_path, "pyproject.toml", 'version = "1.1.0"\n')
    _commit(git, "Release 1.1.0")

    result = dp.run_check(tmp_path, "main", _ledger(baseline))

    assert result.complete
    assert result.commits_scanned == 2
    merged, cut = result.commits
    assert merged.pr == "12"
    assert [c.detail for c in merged.candidates if c.kind == "changelog"] == [
        "**Topics with an agent.** Keep several topics next to the main conversation.",
        "A topic can be renamed.",
    ]
    assert merged.queues == [dp.NEEDS_REVIEW]
    assert merged.review_features == ["agents.topics"]
    assert cut.release == "1.1.0"
    assert not [c for c in cut.candidates if c.kind == "changelog"]


def test_a_checkpoint_off_the_target_history_blocks_the_check(tmp_path):
    git = _repo(tmp_path)
    _write(tmp_path, "README.md", "a\n")
    _commit(git, "base")
    git.run("checkout", "-q", "-b", "side")
    _write(tmp_path, "README.md", "side\n")
    side = _commit(git, "side")
    git.run("checkout", "-q", "main")

    result = dp.run_check(tmp_path, "main", _ledger(side))

    assert not result.complete
    assert result.blocked and "not an ancestor" in result.blocked
    assert result.commits == []


def test_classification_weighs_a_candidate_by_where_the_feature_stands():
    def feature(fid: str, current: str, intent: str, sources: dict) -> dict:
        return {"id": fid, "title": fid, "current": current, "intent": intent, "sources": sources, "evidence": "x"}

    ledger = {
        "features": [
            feature("wallet", "browser", "browser", {"routes": ["wallet"], "docs": ["agent-wallet"]}),
            feature("library.facets", "missing", "native", {"openapi": ["GET /api/library/facets/{facet}"]}),
            feature("admin.console", "missing", "out_of_scope", {"routes": ["admin"]}),
            feature("inbox", "native", "native", {"docs": ["notifications"]}),
        ]
    }
    index = dp.FeatureIndex(ledger, {"library": ["app/web/templates/library.html"]})

    def queues(*candidates: dp.Candidate) -> list[str]:
        for candidate in candidates:
            candidate.features = index.match(candidate)
        return dp.classify(list(candidates), index)[0]

    assert queues(dp.Candidate("docs", "agent-wallet", "changed", user_facing=True)) == [dp.IGNORED]
    assert queues(dp.Candidate("route", "wallet", "changed", user_facing=True)) == [dp.NEEDS_REVIEW]
    assert queues(dp.Candidate("openapi", "GET /api/library/facets/{facet}", "changed")) == [dp.NEEDS_REVIEW]
    assert queues(dp.Candidate("route", "admin", "changed")) == [dp.IGNORED]
    assert queues(dp.Candidate("docs", "notifications", "changed", user_facing=True)) == [dp.NEEDS_REVIEW]
    assert queues(dp.Candidate("route", "decisions", "added", user_facing=True)) == [dp.UNMAPPED]
    assert queues(dp.Candidate("route", "admin.users", "added", user_facing=False)) == [dp.IGNORED]
    assert queues(
        dp.Candidate("docs", "notifications", "changed", user_facing=True),
        dp.Candidate("route", "decisions", "added", user_facing=True),
    ) == [dp.NEEDS_REVIEW, dp.UNMAPPED]


def test_a_single_head_page_is_tracked_through_its_route_file_and_feature_folder(tmp_path):
    _write(tmp_path, "web/pages/inbox.json", '{"path": "/inbox", "route": {"spa": true, "admin": false}}')
    _write(
        tmp_path,
        "web/src/routes/inbox.tsx",
        "import { InboxPage } from '../features/notifications/InboxPage'\nimport { Card } from '../patterns/Card'\n",
    )
    _write(tmp_path, "web/src/features/notifications/InboxPage.tsx", "export const InboxPage = 1\n")
    inventory = dp.build_inventory(dp.WorkTree(tmp_path), dp.Memo())
    inbox = {"id": "inbox", "title": "Inbox", "current": "native", "intent": "native", "evidence": "x"}
    index = dp.FeatureIndex({"features": [{**inbox, "sources": {"routes": ["inbox"]}}]}, inventory.route_heads)
    changed = dp.Candidate("path", "web/src/features/notifications/InboxPage.tsx", "M")
    changed.features = index.match(changed)

    assert inventory.route_heads["inbox"] == ["web/src/features/notifications/", "web/src/routes/inbox.tsx"]
    assert changed.features == ["inbox"]
    assert index.match(dp.Candidate("path", "web/src/patterns/Card.tsx", "M")) == []
    assert dp.classify([changed], index)[0] == [dp.NEEDS_REVIEW]
