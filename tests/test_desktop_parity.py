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
    assert all(c.user_facing for c in merged.candidates if c.kind == "changelog")
    assert merged.queues == [dp.NEEDS_REVIEW, dp.UNMAPPED]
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
    added_bullet = dp.Candidate("changelog", "changelog.d/x.md", "added", "New page", user_facing=True, group="Added")
    internal_bullet = dp.Candidate("changelog", "changelog.d/y.md", "added", "Refactor", group="Internal")
    assert queues(added_bullet) == [dp.UNMAPPED]
    assert queues(internal_bullet) == [dp.IGNORED]
    assert queues(dp.Candidate("docs", "notifications", "changed", user_facing=True), added_bullet) == [
        dp.NEEDS_REVIEW,
        dp.UNMAPPED,
    ]

    def attributed(*candidates: dp.Candidate) -> list[str]:
        for candidate in candidates:
            candidate.features = index.match(candidate)
        dp.attribute_bullets(list(candidates), index)
        return dp.classify(list(candidates), index)[0]

    def bullet() -> dp.Candidate:
        return dp.Candidate("changelog", "changelog.d/z.md", "added", "Admin page", user_facing=True, group="Added")

    assert attributed(dp.Candidate("route", "admin", "changed"), bullet()) == [dp.IGNORED]
    assert attributed(
        dp.Candidate("route", "admin", "changed"),
        dp.Candidate("docs", "notifications", "changed", user_facing=True),
        bullet(),
    ) == [dp.NEEDS_REVIEW]
    assert attributed(dp.Candidate("docs", "notifications", "changed", user_facing=True), bullet()) == [
        dp.NEEDS_REVIEW,
        dp.UNMAPPED,
    ]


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


RAIL_BEFORE = """
{% if can_company_decisions %}
<a class="rail-i" href="/decisions" id="nav-decisions"><span class="rail-i-label">Decisions</span></a>
{% endif %}
<a class="rail-i {% if _on_wallet %}on{% endif %}" href="/wallet" id="nav-wallet"><span>Wallet</span></a>
"""


def test_a_rail_row_changes_with_its_label_gate_or_destination():
    renamed = RAIL_BEFORE.replace(">Decisions<", ">Company decisions<")
    regated = RAIL_BEFORE.replace("can_company_decisions", "can_company_decisions and not named_browse_destinations")
    moved = RAIL_BEFORE.replace('href="/wallet"', 'href="/wallet/purchases"')

    def changed(after: str) -> list[tuple[str, str]]:
        return [(c.ref, c.change) for c in dp.rail_changes(RAIL_BEFORE, after)]

    assert changed(RAIL_BEFORE) == []
    assert changed(renamed) == [("nav-decisions", "changed")]
    assert changed(regated) == [("nav-decisions", "changed")]
    assert ("nav-wallet", "changed") in changed(moved)


REACT_RAIL_BEFORE = """
  const workflowsRow = can.can_workflows ? (
    <Row
      id="nav-workflows"
      href="/workflows"
      onClick={(e) => { if (e.metaKey) return }}
      label="Workflows"
    />
  ) : null
  {can.can_wallet && <Row id="nav-wallet" href="/wallet" icon={<Glyphs.wallet />} label="Wallet" />}
"""


def test_a_react_rail_row_changes_with_its_label_gate_or_destination():
    renamed = REACT_RAIL_BEFORE.replace('label="Workflows"', 'label="Flows"')
    regated = REACT_RAIL_BEFORE.replace("can.can_workflows ?", "can.can_workflows && !named ?")
    moved = REACT_RAIL_BEFORE.replace('href="/wallet"', 'href="/wallet/purchases"')

    def changed(after: str) -> list[tuple[str, str]]:
        return [(c.ref, c.change) for c in dp.rail_changes(REACT_RAIL_BEFORE, after)]

    assert changed(REACT_RAIL_BEFORE) == []
    assert changed(renamed) == [("nav-workflows", "changed")]
    assert changed(regated) == [("nav-workflows", "changed")]
    assert ("nav-wallet", "changed") in changed(moved)


REACT_MENU_LINK_BEFORE = """
  {user.admin ? (
    <MenuLink className="app-user-menu-item" icon="settings" href="/admin" id="rail-admin-link" active={adminPage}>
      Admin
    </MenuLink>
  ) : null}
"""


def test_a_react_rail_row_without_a_label_prop_is_labelled_by_its_child_text():
    renamed = REACT_MENU_LINK_BEFORE.replace("      Admin\n", "      Console\n")

    assert "label=Admin;" in dict(dp.jsx_rail_rows(REACT_MENU_LINK_BEFORE))["rail-admin-link"]
    assert [(c.ref, c.change) for c in dp.rail_changes(REACT_MENU_LINK_BEFORE, renamed)] == [
        ("rail-admin-link", "changed")
    ]


REACT_NESTED_MENU_LINK_BEFORE = """
  {user.admin_paused ? (
    <MenuLink className="app-user-menu-item is-state" icon="lock" href="/settings/access#admin-mode" id="rail-admin-link">
      Admin paused <span className="app-user-menu-hint">Resume in Settings</span>
    </MenuLink>
  ) : null}
"""


def test_a_react_rail_row_label_includes_text_inside_nested_elements():
    reworded = REACT_NESTED_MENU_LINK_BEFORE.replace("Resume in Settings", "Turn back on in Settings")

    assert (
        "label=Admin paused Resume in Settings;"
        in dict(dp.jsx_rail_rows(REACT_NESTED_MENU_LINK_BEFORE))["rail-admin-link"]
    )
    assert [(c.ref, c.change) for c in dp.rail_changes(REACT_NESTED_MENU_LINK_BEFORE, reworded)] == [
        ("rail-admin-link", "changed")
    ]


def test_an_operation_id_rename_is_a_change_matched_by_either_id():
    before = {"GET /api/v1/chat-channels/rail": {"operation_id": "rail_get", "digest": "d1"}}
    after = {"GET /api/v1/chat-channels/rail": {"operation_id": "channel_rail_get", "digest": "d1"}}
    feature = {"id": "rail.channels_section", "current": "native", "intent": "native", "evidence": "x"}
    index = dp.FeatureIndex({"features": [{**feature, "sources": {"openapi": ["rail_get"]}}]}, {})

    (renamed,) = dp.openapi_changes(before, after)

    assert renamed.change == "changed"
    assert renamed.extra == {"operation_id": "channel_rail_get", "previous_operation_id": "rail_get"}
    assert index.match(renamed) == ["rail.channels_section"]
    assert dp.openapi_changes(before, before) == []


def test_a_group_callback_is_the_group_command_with_its_options():
    main = "from cli.commands.search import search_app\napp = typer.Typer()\napp.add_typer(search_app, name='search')\n"
    search = (
        "search_app = typer.Typer()\n"
        "@search_app.callback(invoke_without_command=True)\n"
        "def run(limit: int = typer.Option(5, '--limit'), json: bool = typer.Option(False, '--json')):\n"
        "    pass\n"
        "@search_app.command('docs')\n"
        "def docs(scope: str = typer.Option('auto', '--scope')):\n"
        "    pass\n"
    )
    trees = {"cli/main.py": dp.parse_python(main), "cli/commands/search.py": dp.parse_python(search)}
    summaries = {path: dp.summarize_module(tree) for path, tree in trees.items() if tree is not None}

    assert dp.resolve_cli(summaries) == {"search": ("--json", "--limit"), "search docs": ("--scope",)}
