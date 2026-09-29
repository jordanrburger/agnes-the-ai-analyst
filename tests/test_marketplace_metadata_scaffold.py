"""Unit tests for the marketplace-metadata.json scaffolder (Gap 2 / #469).

Covers the three things that matter:

1. Derivation — display_name / tagline / invocation / when_to_use are computed
   from marketplace.json + plugin.json + SKILL.md / agent frontmatter.
2. The 3-way merge contract — a human edit always wins, an untouched machine
   field regenerates when the source changes, and KEEP fields are never
   touched.
3. Round-trip — the emitted document is consumed cleanly by the real runtime
   parser (src.marketplace_metadata) and the inner names line up with
   src.marketplace_listing.
"""

from __future__ import annotations

import json
import random
import re
import time

import pytest

from src.marketplace_listing import list_inner_agents, list_inner_skills
from src.marketplace_metadata import (
    MARKETPLACE_METADATA_REL,
    resolve_inner_metadata,
    resolve_plugin_metadata,
)
from src.marketplace_metadata_scaffold import (
    ScaffoldError,
    comparable_view,
    humanize,
    render_document,
    scaffold_metadata,
)

FIXED_TS = "2026-05-29T00:00:00Z"


# --------------------------------------------------------------------------- #
# Fixture builders
# --------------------------------------------------------------------------- #


def _fm(fields: dict) -> str:
    body = "".join(f"{k}: {v}\n" for k, v in fields.items())
    return f"---\n{body}---\n\n# Body\n\nSome content.\n"


def _write_skill(plugin_dir, dir_name: str, frontmatter: dict) -> None:
    d = plugin_dir / "skills" / dir_name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(_fm(frontmatter), encoding="utf-8")


def _write_agent(plugin_dir, file_stem: str, frontmatter: dict) -> None:
    d = plugin_dir / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{file_stem}.md").write_text(_fm(frontmatter), encoding="utf-8")


def _write_plugin_json(plugin_dir, name: str, description: str) -> None:
    cp = plugin_dir / ".claude-plugin"
    cp.mkdir(parents=True, exist_ok=True)
    (cp / "plugin.json").write_text(
        json.dumps({"name": name, "version": "1.0.0", "description": description}),
        encoding="utf-8",
    )


def _write_manifest(root, plugins: list) -> None:
    cp = root / ".claude-plugin"
    cp.mkdir(parents=True, exist_ok=True)
    entries = [{"name": p, "source": f"./plugins/{p}"} for p in plugins]
    (cp / "marketplace.json").write_text(
        json.dumps({"name": "dept-marketplace", "plugins": entries}),
        encoding="utf-8",
    )


def _make_dept_howto(root):
    """Re-create the example-template `dept-howto` plugin shape: 2 skills (one
    with an argument-hint, one knowledge-only) + 1 agent."""
    _write_manifest(root, ["dept-howto"])
    pdir = root / "plugins" / "dept-howto"
    _write_plugin_json(
        pdir,
        "dept-howto",
        "How-to guides and onboarding skills for the team. Covers tools and getting started.",
    )
    _write_skill(
        pdir,
        "gws-onboarding",
        {
            "name": "gws-onboarding",
            "description": "Guides a new team member through Google Workspace setup.",
            "argument-hint": "<role>",
            "user-invocable": "true",
        },
    )
    _write_skill(
        pdir,
        "asana-setup",
        {
            "name": "asana-setup",
            "description": "Step-by-step guide for setting up Asana as a new hire.",
        },
    )
    _write_agent(
        pdir,
        "onboarding-guide",
        {
            "name": "onboarding-guide",
            "description": "Onboarding assistant. Answers questions about tools and processes.",
        },
    )
    return pdir


def _section(doc, plugin):
    return doc["plugins"][plugin]


# --------------------------------------------------------------------------- #
# humanize
# --------------------------------------------------------------------------- #


def test_humanize_basic():
    assert humanize("dept-howto") == "Dept Howto"
    assert humanize("gws-onboarding") == "Gws Onboarding"
    assert humanize("asana_setup") == "Asana Setup"
    assert humanize("query") == "Query"


def test_humanize_preserves_internal_caps():
    # Only the first char of each token is forced upper — internal caps stay.
    assert humanize("APIClient-helper") == "APIClient Helper"


# --------------------------------------------------------------------------- #
# Fresh derivation
# --------------------------------------------------------------------------- #


def test_fresh_scaffold_derives_all_fields(tmp_path):
    _make_dept_howto(tmp_path)
    doc, report = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)

    plugin = _section(doc, "dept-howto")
    assert plugin["display_name"] == "Dept Howto"
    assert plugin["tagline"].startswith("How-to guides and onboarding skills")

    skills = plugin["skills"]
    # argument-hint flows into the invocation string
    assert skills["gws-onboarding"]["invocation"] == "/dept-howto:gws-onboarding <role>"
    assert skills["gws-onboarding"]["display_name"] == "Gws Onboarding"
    assert skills["gws-onboarding"]["when_to_use"].startswith("Guides a new team member")
    # no argument-hint → bare invocation
    assert skills["asana-setup"]["invocation"] == "/dept-howto:asana-setup"

    agent = plugin["agents"]["onboarding-guide"]
    assert agent["invocation"] == "@dept-howto:onboarding-guide"
    assert agent["display_name"] == "Onboarding Guide"

    assert report.plugins == ["dept-howto"]
    assert len(report.skills) == 2
    assert len(report.agents) == 1
    # Fresh run: every derived field is freshly generated.
    assert report.status_counts().get("generated", 0) >= 6


def test_generated_block_records_owned_fields(tmp_path):
    _make_dept_howto(tmp_path)
    doc, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    gen = doc["_generated"]
    assert gen["by"] == "agnes-marketplace-scaffold"
    assert gen["at"] == FIXED_TS
    fields = gen["fields"]
    assert "display_name" in fields["plugins/dept-howto"]
    assert "tagline" in fields["plugins/dept-howto"]
    assert "invocation" in fields["plugins/dept-howto/skills/gws-onboarding"]
    assert "when_to_use" in fields["plugins/dept-howto/skills/asana-setup"]
    assert "invocation" in fields["plugins/dept-howto/agents/onboarding-guide"]


# --------------------------------------------------------------------------- #
# Merge contract
# --------------------------------------------------------------------------- #


def test_keep_fields_and_human_authored_values_preserved(tmp_path):
    """A field present in the file that the scaffolder never generated (here a
    hand-written display_name + a cover_photo KEEP field) survives a run."""
    _make_dept_howto(tmp_path)
    existing = {
        "plugins": {
            "dept-howto": {
                "cover_photo": ".agnes/dept-howto.png",
                "category": "Knowledge",
                "display_name": "Department How-To",  # human, no provenance
            }
        }
    }
    doc, report = scaffold_metadata(tmp_path, existing=existing, generated_at=FIXED_TS)
    plugin = _section(doc, "dept-howto")
    # KEEP fields untouched
    assert plugin["cover_photo"] == ".agnes/dept-howto.png"
    assert plugin["category"] == "Knowledge"
    # Human display_name kept (no prior provenance hash → kept-human)
    assert plugin["display_name"] == "Department How-To"
    assert ("plugins/dept-howto", "display_name", "kept-human") in report.actions
    # And the kept-human field is NOT recorded as machine-owned.
    assert "display_name" not in doc["_generated"]["fields"].get("plugins/dept-howto", {})


def test_human_edit_of_generated_field_wins_on_rerun(tmp_path):
    _make_dept_howto(tmp_path)
    # First run generates everything (and records provenance hashes).
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    # A curator polishes the generated tagline.
    doc1["plugins"]["dept-howto"]["tagline"] = "Onboarding, the easy way."
    # Second run feeds the edited doc back in.
    doc2, report = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    assert doc2["plugins"]["dept-howto"]["tagline"] == "Onboarding, the easy way."
    assert ("plugins/dept-howto", "tagline", "kept-edited") in report.actions
    # Ownership released — the edited field is no longer tracked as generated.
    assert "tagline" not in doc2["_generated"]["fields"].get("plugins/dept-howto", {})


def test_untouched_generated_field_regenerates_on_source_change(tmp_path):
    pdir = _make_dept_howto(tmp_path)
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    # The plugin description changes upstream; the curator never touched the tagline.
    _write_plugin_json(pdir, "dept-howto", "A brand new description for the plugin.")
    doc2, report = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    assert doc2["plugins"]["dept-howto"]["tagline"] == "A brand new description for the plugin."
    assert ("plugins/dept-howto", "tagline", "regenerated") in report.actions


def test_generated_field_removed_when_source_disappears(tmp_path):
    """A generated DRAFT field (tagline) whose upstream source is deleted is
    cleaned up — not left to masquerade as human content on the next run."""
    pdir = _make_dept_howto(tmp_path)
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    assert doc1["plugins"]["dept-howto"]["tagline"]  # was generated

    # Description removed upstream; the curator never touched the tagline.
    _write_plugin_json(pdir, "dept-howto", "")
    doc2, report = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    assert "tagline" not in doc2["plugins"]["dept-howto"]
    assert ("plugins/dept-howto", "tagline", "removed") in report.actions
    # Regression: --check used to silently pass here; now it sees the drift.
    assert comparable_view(doc1) != comparable_view(doc2)

    # If the source returns with a new value, the field regenerates (not frozen).
    _write_plugin_json(pdir, "dept-howto", "A fresh tagline.")
    doc3, _ = scaffold_metadata(tmp_path, existing=doc2, generated_at=FIXED_TS)
    assert doc3["plugins"]["dept-howto"]["tagline"] == "A fresh tagline."


def test_human_edit_survives_source_removal(tmp_path):
    """A human-edited field whose upstream source later disappears is kept —
    only untouched machine values are cleaned up."""
    pdir = _make_dept_howto(tmp_path)
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    doc1["plugins"]["dept-howto"]["tagline"] = "Hand-polished tagline."
    _write_plugin_json(pdir, "dept-howto", "")  # source gone
    doc2, report = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    assert doc2["plugins"]["dept-howto"]["tagline"] == "Hand-polished tagline."
    assert ("plugins/dept-howto", "tagline", "kept-edited") in report.actions


def test_rename_skill_regenerates_invocation(tmp_path):
    pdir = _make_dept_howto(tmp_path)
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    # Curator renames the skill via its frontmatter `name`.
    _write_skill(
        pdir,
        "gws-onboarding",
        {
            "name": "google-workspace",
            "description": "Guides a new team member through Google Workspace setup.",
            "argument-hint": "<role>",
        },
    )
    doc2, _ = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    skills = doc2["plugins"]["dept-howto"]["skills"]
    assert skills["google-workspace"]["invocation"] == "/dept-howto:google-workspace <role>"
    # Old name kept as an orphan (never deleted), new name added.
    assert "gws-onboarding" in skills


def test_idempotent_no_op_second_run(tmp_path):
    _make_dept_howto(tmp_path)
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    doc2, report = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    assert comparable_view(doc1) == comparable_view(doc2)
    # Nothing changed the second time.
    assert report.status_counts().get("generated", 0) == 0
    assert report.status_counts().get("regenerated", 0) == 0
    assert not report.wrote_changes()


# --------------------------------------------------------------------------- #
# Orphans / odd inputs
# --------------------------------------------------------------------------- #


def test_orphan_plugin_in_file_is_kept_and_reported(tmp_path):
    _make_dept_howto(tmp_path)
    existing = {"plugins": {"removed-plugin": {"display_name": "Gone"}}}
    doc, report = scaffold_metadata(tmp_path, existing=existing, generated_at=FIXED_TS)
    assert doc["plugins"]["removed-plugin"]["display_name"] == "Gone"
    assert "plugins/removed-plugin" in report.orphans


def test_all_inners_removed_are_reported_as_orphans(tmp_path):
    """Deleting every skill of a plugin keeps the metadata but reports each as
    an orphan — consistent with removing only some of them."""
    import shutil

    pdir = _make_dept_howto(tmp_path)
    doc1, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    shutil.rmtree(pdir / "skills")
    doc2, report = scaffold_metadata(tmp_path, existing=doc1, generated_at=FIXED_TS)
    skills = doc2["plugins"]["dept-howto"]["skills"]
    # Data preserved (never deleted)...
    assert set(skills) == {"gws-onboarding", "asana-setup"}
    # ...and surfaced as orphans.
    assert "plugins/dept-howto/skills/gws-onboarding" in report.orphans
    assert "plugins/dept-howto/skills/asana-setup" in report.orphans


def test_remote_source_skips_enumeration_but_keeps_plugin_fields(tmp_path):
    cp = tmp_path / ".claude-plugin"
    cp.mkdir(parents=True)
    (cp / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "m",
                "plugins": [
                    {
                        "name": "remote-plugin",
                        "description": "A plugin sourced from a git URL.",
                        "source": "https://github.com/x/y",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    doc, report = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    plugin = doc["plugins"]["remote-plugin"]
    assert plugin["display_name"] == "Remote Plugin"
    assert plugin["tagline"] == "A plugin sourced from a git URL."
    assert "skills" not in plugin and "agents" not in plugin
    assert any("remote source" in w for w in report.warnings)


def test_traversal_source_is_rejected_not_mangled(tmp_path):
    """A `source` that escapes the repo via `..` is skipped with a warning —
    not silently rewritten into an in-repo sibling lookup."""
    cp = tmp_path / ".claude-plugin"
    cp.mkdir(parents=True)
    (cp / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "m",
                "plugins": [
                    {
                        "name": "escapee",
                        "description": "Tries to escape the repo root.",
                        "source": "../outside",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    doc, report = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    plugin = doc["plugins"]["escapee"]
    # Plugin-level fields still come from the manifest entry.
    assert plugin["display_name"] == "Escapee"
    assert plugin["tagline"] == "Tries to escape the repo root."
    # No enumeration, and the unsafe source is flagged.
    assert "skills" not in plugin and "agents" not in plugin
    assert any("unsafe" in w or "escape" in w for w in report.warnings)


def test_malformed_plugin_json_warns_and_falls_back(tmp_path):
    """A present-but-broken plugin.json is flagged (not silently swallowed);
    plugin-level fields fall back to the manifest entry."""
    _write_manifest(tmp_path, ["broken"])
    cp = tmp_path / "plugins" / "broken" / ".claude-plugin"
    cp.mkdir(parents=True)
    (cp / "plugin.json").write_text("{ not valid json", encoding="utf-8")
    doc, report = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    assert doc["plugins"]["broken"]["display_name"] == "Broken"
    assert any("plugin.json" in w for w in report.warnings)


def test_missing_manifest_raises(tmp_path):
    try:
        scaffold_metadata(tmp_path, existing={})
    except ScaffoldError as e:
        assert "manifest" in str(e)
    else:
        raise AssertionError("expected ScaffoldError for missing marketplace.json")


# --------------------------------------------------------------------------- #
# Parity + round-trip with the rest of Agnes
# --------------------------------------------------------------------------- #


def test_inner_names_match_marketplace_listing(tmp_path):
    """The scaffolder's skill/agent keys must equal what Agnes resolves at
    request time, or the enrichment would never attach."""
    pdir = _make_dept_howto(tmp_path)
    doc, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    assert sorted(doc["plugins"]["dept-howto"]["skills"]) == sorted(list_inner_skills(pdir))
    assert sorted(doc["plugins"]["dept-howto"]["agents"]) == sorted(list_inner_agents(pdir))


def test_output_round_trips_through_runtime_parser(tmp_path):
    """The emitted document is consumed by the real parser without loss."""
    _make_dept_howto(tmp_path)
    doc, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)

    plugin_resolved = resolve_plugin_metadata(doc, "dept-howto")
    assert plugin_resolved["display_name"] == "Dept Howto"
    assert plugin_resolved["tagline"].startswith("How-to guides")

    skill_resolved = resolve_inner_metadata(doc, "dept-howto", "skills", "gws-onboarding")
    assert skill_resolved["invocation"] == "/dept-howto:gws-onboarding <role>"
    assert skill_resolved["display_name"] == "Gws Onboarding"
    assert skill_resolved["when_to_use"].startswith("Guides a new team member")

    agent_resolved = resolve_inner_metadata(doc, "dept-howto", "agents", "onboarding-guide")
    assert agent_resolved["invocation"] == "@dept-howto:onboarding-guide"


def test_generated_block_is_ignored_by_runtime_parser(tmp_path):
    """The provenance block must not leak into any resolved plugin/skill."""
    _make_dept_howto(tmp_path)
    doc, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    # `_generated` is a top-level sibling of `plugins`; the parser only reads
    # `plugins`, so resolving a plugin named "_generated" yields nothing.
    assert resolve_plugin_metadata(doc, "_generated") == {}


def test_render_document_is_valid_json_with_trailing_newline(tmp_path):
    _make_dept_howto(tmp_path)
    doc, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    rendered = render_document(doc)
    assert rendered.endswith("\n")
    assert json.loads(rendered)["plugins"]["dept-howto"]["display_name"] == "Dept Howto"


# --------------------------------------------------------------------------- #
# --check view
# --------------------------------------------------------------------------- #


def test_comparable_view_detects_out_of_sync_then_in_sync(tmp_path):
    _make_dept_howto(tmp_path)
    # Empty file vs scaffolded → out of sync.
    doc, _ = scaffold_metadata(tmp_path, existing={}, generated_at=FIXED_TS)
    assert comparable_view({}) != comparable_view(doc)
    # Scaffolded file re-scaffolds to the same view → in sync (timestamp ignored).
    doc2, _ = scaffold_metadata(tmp_path, existing=doc, generated_at="2099-01-01T00:00:00Z")
    assert comparable_view(doc) == comparable_view(doc2)


# --------------------------------------------------------------------------- #
# CLI command — agnes marketplace scaffold-metadata
# --------------------------------------------------------------------------- #


def test_cli_dry_run_json_prints_document_and_writes_nothing(tmp_path):
    from cli.commands.marketplace import marketplace_app
    from tests._cli import CliRunner

    _make_dept_howto(tmp_path)
    result = CliRunner().invoke(
        marketplace_app,
        ["scaffold-metadata", str(tmp_path), "--dry-run", "--json"],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["plugins"]["dept-howto"]["display_name"] == "Dept Howto"
    # --dry-run must not touch the disk.
    assert not (tmp_path / MARKETPLACE_METADATA_REL).exists()


def test_cli_write_then_check_roundtrip(tmp_path):
    from cli.commands.marketplace import marketplace_app
    from tests._cli import CliRunner

    runner = CliRunner()
    _make_dept_howto(tmp_path)

    # Before writing, --check reports drift and exits non-zero (CI gate).
    pre = runner.invoke(marketplace_app, ["scaffold-metadata", str(tmp_path), "--check"])
    assert pre.exit_code == 1, pre.output

    # The write path produces the on-disk file.
    wrote = runner.invoke(marketplace_app, ["scaffold-metadata", str(tmp_path)])
    assert wrote.exit_code == 0, wrote.output
    target = tmp_path / MARKETPLACE_METADATA_REL
    assert target.is_file()
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert on_disk["plugins"]["dept-howto"]["display_name"] == "Dept Howto"

    # A freshly-written file is in sync → --check exits 0 (timestamp ignored).
    post = runner.invoke(marketplace_app, ["scaffold-metadata", str(tmp_path), "--check"])
    assert post.exit_code == 0, post.output


# --------------------------------------------------------------------------- #
# Frontmatter matching stays linear-time
#
# ``_parse_frontmatter`` used ``_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)
# \n---", re.DOTALL)``, the same pattern PR #3041 replaced at 8 other call
# sites (see ``src.store_guardrails._frontmatter.match_frontmatter``) because
# it is quadratic on a run of whitespace after the opener with no closing
# ``---``. This module's own ``_enumerate_skills`` / ``_enumerate_agents``
# feed it ``.read_text()`` off disk with no size cap, over content a curator
# did not necessarily author themselves (SKILL.md / agent frontmatter from a
# third-party-contributed marketplace repo).
#
# ``_match_frontmatter`` below mirrors ``match_frontmatter`` byte-for-byte
# (see its docstring for why it is a local copy rather than an import). The
# two test classes mirror ``tests/test_store_frontmatter.py``'s
# ``TestFrontmatterMatchIsLinear`` / ``TestFrontmatterMatchReadsExactly
# TheRegexDid`` from PR #3041, adapted to this module's vendored function.
# --------------------------------------------------------------------------- #

_FRONTMATTER_N = 100_000

#: One hostile input per unbounded piece of the old pattern, each paired with
#: the body the fix must still produce (or ``None`` when nothing should
#: match).
_HOSTILE_FRONTMATTER_INPUTS = {
    "no newline anywhere after the opener": ("---" + " " * _FRONTMATTER_N, None),
    "newlines after the opener, no closing --- anywhere": (
        "---" + "\n" * _FRONTMATTER_N,
        None,
    ),
    "one real newline, then an unclosed body": ("---\n" + "x" * _FRONTMATTER_N, None),
    "whitespace-heavy opener before a real block": (
        "---" + " \n" * (_FRONTMATTER_N // 2) + "name: x\n---",
        "name: x",
    ),
    "long real body then a real closer": (
        "---\n" + ("a" * _FRONTMATTER_N) + "\n---",
        "a" * _FRONTMATTER_N,
    ),
}


class TestFrontmatterMatchIsLinear:
    """A curator's own local ``agnes marketplace scaffold`` run hangs — not a
    shared server — but a curated marketplace repo is explicitly
    third-party-contributable, so the content this walks is not necessarily
    the curator's own. 100,000 chars of hostile input must still resolve in
    well under the old pattern's multi-second-to-tens-of-seconds hang.
    """

    @pytest.mark.parametrize("case", sorted(_HOSTILE_FRONTMATTER_INPUTS))
    def test_a_long_run_in_any_position_stays_linear(self, case):
        from src.marketplace_metadata_scaffold import _match_frontmatter

        text, expected_body = _HOSTILE_FRONTMATTER_INPUTS[case]

        started = time.monotonic()
        m = _match_frontmatter(text)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{case}: {elapsed:.1f}s"
        if expected_body is None:
            assert m is None, case
        else:
            body_start, body_end, _match_end = m
            assert text[body_start:body_end] == expected_body, case


# ── the replacement reads a document exactly as the regex did ───────────────

_OLD_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---", re.DOTALL)


def _old_match_frontmatter(text: str):
    """``(body_start, body_end, match_end)`` per the OLD regex, or ``None``.

    Kept HERE, as the oracle the replacement is compared with — never
    imported from the module under test (the old pattern no longer lives
    there once the fix lands).
    """
    m = _OLD_FRONTMATTER_RE.match(text)
    if not m:
        return None
    return (m.start(1), m.end(1), m.end())


#: Edge cases proven by hand against the old regex's own backtracking order —
#: identical to ``tests/test_store_frontmatter.py``'s set, since the pattern
#: (and therefore its traps) is byte-for-byte the same one.
_FRONTMATTER_EDGE_CASES = [
    "",
    "-",
    "--",
    "---",
    "---\n",
    "x---\nname: y\n---",
    "x\n---\nname: y\n---",
    " ---\nname: x\n---",
    "---\n---",
    "---\n\n---",
    "---\n\n\n---",
    "--- \n---",
    "----\nname: x\n---",
    "---\r\nname: x\r\n---",
    "---  \n  \nname: x\n---",
    "---\nname: x\n---",
    "---\nname: x\n---\nbody",
    "---\n\n---\n\n---",
    "---\n---\n---",
    "---\n\n\n\n\n---",
    "---\n     \n---",
    "---     \n---",
    "---\t\n\t\n---",
    "---\nname: x\n---\n---\nname: y\n---",
    "---\n---x",
    "---\nx\n---x",
    "---\nx\n----",
    "---\n---\n---\n---",
    "---\n\n---\n---",
    "---\n---\n\n---",
    "---\n\n---\n\n---\n\n---",
    "---" + "\n" * 5 + "---",
    "---" + " " * 5 + "\n---",
    "---\n" + "\xa0" * 3 + "\n---",
]


class TestFrontmatterMatchReadsExactlyAsTheRegexDid:
    """Replacing the regex was a change of algorithm, not of behaviour, so
    the OLD pattern is the oracle: the edge cases above plus seeded random
    strings over the characters that matter — ``-``, ``\\n``, ``\\r``,
    space, tab, another Unicode whitespace character, and ordinary letters —
    including a corpus biased toward several ``---``-delimited blocks in a
    row, the shape that distinguishes "the nearest closer" from "the RIGHT
    one for this candidate to use".
    """

    def test_match_frontmatter_gives_the_span_the_regex_did(self):
        from src.marketplace_metadata_scaffold import _match_frontmatter

        rng = random.Random(20260929)
        alphabet = ["-", "\n", "\r", " ", "\t", "\xa0", "\x1c", "a", "n", ":", "x"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40))) for _ in range(20_000)]
        biased = ["---" + "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60))) for _ in range(20_000)]
        block_alphabet = ["-", "\n", "-", "\n", " ", "\t", "a"]
        multi_block = [
            "---" + "".join(rng.choice(block_alphabet) for _ in range(rng.randint(0, 30))) for _ in range(20_000)
        ]

        with_match = 0
        for case in _FRONTMATTER_EDGE_CASES + fuzz + biased + multi_block:
            expected = _old_match_frontmatter(case)
            with_match += expected is not None
            assert _match_frontmatter(case) == expected, repr(case)
        assert with_match > 500, "the generator stopped producing matches; the comparison proves little"


class TestParseFrontmatterUnchanged:
    """``_parse_frontmatter`` is the actual consumer — it must keep reading
    every document the regex-backed version read, now routed through
    ``_match_frontmatter``."""

    def test_still_parses_simple_frontmatter(self):
        from src.marketplace_metadata_scaffold import _parse_frontmatter

        text = "---\nname: my-skill\ndescription: Something useful\n---\nBody"
        assert _parse_frontmatter(text) == {
            "name": "my-skill",
            "description": "Something useful",
        }

    def test_no_frontmatter_returns_empty(self):
        from src.marketplace_metadata_scaffold import _parse_frontmatter

        assert _parse_frontmatter("Just a body, no fences.") == {}

    def test_comments_and_blank_lines_ignored(self):
        from src.marketplace_metadata_scaffold import _parse_frontmatter

        fm = _parse_frontmatter("---\n# a comment\n\nname: x\n---\n")
        assert fm == {"name": "x"}
