from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from services.session_processors import usage_lib
from services.session_processors.usage_lib import MarketplaceItemLookup, ParsedEvent, _attribute_event
from src import marketplace_item_index
from src.marketplace_item_index import build_bare_name_index, load_bare_name_index, lookup_bare_name


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _skill(plugin_dir: Path, folder: str, name: str | None = None) -> None:
    front = f"---\nname: {name}\ndescription: d\n---\n" if name else "---\ndescription: d\n---\n"
    _write(plugin_dir / "skills" / folder / "SKILL.md", front + "body\n")


def _agent(plugin_dir: Path, stem: str, name: str | None = None) -> None:
    front = f"---\nname: {name}\n---\n" if name else "---\ndescription: d\n---\n"
    _write(plugin_dir / "agents" / f"{stem}.md", front + "body\n")


def _command(plugin_dir: Path, stem: str) -> None:
    _write(plugin_dir / "commands" / f"{stem}.md", "---\ndescription: d\n---\nbody\n")


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return tmp_path


def _curated(data_dir: Path, marketplace_id: str, plugin: str) -> Path:
    return data_dir / "marketplaces" / marketplace_id / "plugins" / plugin


def _flea_plugin(data_dir: Path, entity_id: str) -> Path:
    return data_dir / "store" / entity_id / "plugin"


def test_bare_curated_skill_maps_to_its_plugin(data_dir):
    wallet = _curated(data_dir, "mp", "wallet")
    _skill(wallet, "folder-name", name="agent-wallet")
    _skill(wallet, "plain-dir")

    index = build_bare_name_index([("mp", "wallet", None)], [])

    assert index.get("skill", "agent-wallet") == ("curated", "skill", "wallet", "agent-wallet")
    assert index.get("skill", "plain-dir") == ("curated", "skill", "wallet", "plain-dir")
    assert index.candidates("skill", "folder-name") == frozenset()


def test_root_level_skill_md_is_discovered(data_dir):
    root_plugin = _curated(data_dir, "mp", "solo")
    _write(root_plugin / "SKILL.md", "---\nname: solo-skill\n---\nbody\n")

    index = build_bare_name_index([("mp", "solo", None)], [])

    assert index.get("skill", "solo-skill") == ("curated", "skill", "solo", "solo-skill")


def test_agents_and_commands_are_indexed_by_kind(data_dir):
    kit = _curated(data_dir, "mp", "kit")
    _agent(kit, "reviewer-file", name="reviewer")
    _agent(kit, "helper")
    _command(kit, "ship")

    index = build_bare_name_index([("mp", "kit", None)], [])

    assert index.get("agent", "reviewer") == ("curated", "agent", "kit", "reviewer")
    assert index.get("agent", "helper") == ("curated", "agent", "kit", "helper")
    assert index.get("command", "ship") == ("curated", "skill", "kit", "ship")


def test_raw_source_decides_the_curated_plugin_dir(data_dir):
    clone = data_dir / "marketplaces" / "mp"
    _write(clone / "SKILL.md", "---\nname: whole-repo\n---\nbody\n")

    index = build_bare_name_index([("mp", "repo-plugin", '{"source": "./"}')], [])

    assert index.get("skill", "whole-repo") == ("curated", "skill", "repo-plugin", "whole-repo")


def test_standalone_flea_entities_map_by_synthetic_name(data_dir):
    index = build_bare_name_index(
        [],
        [("e1", "xlsx-by-alice", "skill"), ("e2", "critic-by-bob", "agent")],
    )

    assert index.get("skill", "xlsx-by-alice") == ("flea", "skill", "", "xlsx-by-alice")
    assert index.get("agent", "critic-by-bob") == ("flea", "agent", "", "critic-by-bob")


def test_flea_plugin_inner_items_map_to_the_flea_plugin(data_dir):
    bundle = _flea_plugin(data_dir, "e3")
    _skill(bundle, "inner", name="inner-skill")
    _agent(bundle, "inner-agent")

    index = build_bare_name_index([], [("e3", "tools-by-carol", "plugin")])

    assert index.get("skill", "inner-skill") == ("flea", "skill", "tools-by-carol", "inner-skill")
    assert index.get("agent", "inner-agent") == ("flea", "agent", "tools-by-carol", "inner-agent")


def test_ambiguous_name_is_excluded(data_dir):
    _skill(_curated(data_dir, "mp", "one"), "shared")
    _skill(_curated(data_dir, "mp", "two"), "shared")
    _skill(_curated(data_dir, "mp", "one"), "unique")

    index = build_bare_name_index([("mp", "one", None), ("mp", "two", None)], [])

    assert index.get("skill", "shared") is None
    assert len(index.candidates("skill", "shared")) == 2
    assert index.get("skill", "unique") is not None


def test_same_plugin_name_in_two_marketplaces_is_not_ambiguous(data_dir):
    _skill(_curated(data_dir, "mp1", "dup"), "design")
    _skill(_curated(data_dir, "mp2", "dup"), "design")

    index = build_bare_name_index([("mp1", "dup", None), ("mp2", "dup", None)], [])

    assert index.get("skill", "design") == ("curated", "skill", "dup", "design")


def test_skill_and_agent_sharing_a_name_resolve_by_kind(data_dir):
    _skill(_curated(data_dir, "mp", "skills-plug"), "review")
    _agent(_curated(data_dir, "mp", "agents-plug"), "review")

    index = build_bare_name_index([("mp", "skills-plug", None), ("mp", "agents-plug", None)], [])

    assert lookup_bare_name(index, "review", None, None) == ("curated", "skill", "skills-plug", "review")
    assert lookup_bare_name(index, None, "review", None) == ("curated", "agent", "agents-plug", "review")


def test_command_lookup_falls_back_to_skill_kind(data_dir):
    _skill(_curated(data_dir, "mp", "p"), "deploy")
    _command(_curated(data_dir, "mp", "q"), "ship")

    index = build_bare_name_index([("mp", "p", None), ("mp", "q", None)], [])

    assert lookup_bare_name(index, None, None, "ship") == ("curated", "skill", "q", "ship")
    assert lookup_bare_name(index, None, None, "deploy") == ("curated", "skill", "p", "deploy")
    assert lookup_bare_name(index, None, None, "exit") is None


def test_missing_marketplace_dir_yields_empty_partial_index(data_dir):
    index = build_bare_name_index([("mp", "absent", None)], [("e9", "gone", "plugin")])

    assert index.targets == {}
    assert index.complete is False


def test_missing_flea_plugin_dir_marks_the_index_partial(data_dir):
    _skill(_curated(data_dir, "mp", "present"), "design")

    index = build_bare_name_index([("mp", "present", None)], [("e9", "gone", "plugin")])

    assert index.get("skill", "design") == ("curated", "skill", "present", "design")
    assert index.complete is False


def test_fully_read_plugins_give_a_complete_index(data_dir):
    _skill(_curated(data_dir, "mp", "present"), "design")
    _skill(_flea_plugin(data_dir, "e1"), "inner")

    index = build_bare_name_index([("mp", "present", None)], [("e1", "kit-by-dan", "plugin"), ("e2", "s", "skill")])

    assert index.complete is True


def test_metadata_only_external_plugin_keeps_the_index_complete(data_dir):
    (data_dir / "marketplaces" / "mp").mkdir(parents=True)

    index = build_bare_name_index([("mp", "remote", '{"source": {"source": "github", "repo": "o/r"}}')], [])

    assert index.complete is True


def test_unreadable_skill_file_marks_the_index_partial(data_dir, monkeypatch):
    from src import plugin_components

    _skill(_curated(data_dir, "mp", "p"), "broken")
    _skill(_curated(data_dir, "mp", "p"), "fine")
    real = plugin_components.read_skill_md

    def flaky(skill_md):
        if skill_md.parent.name == "broken":
            raise OSError("permission denied")
        return real(skill_md)

    monkeypatch.setattr(plugin_components, "read_skill_md", flaky)

    index = build_bare_name_index([("mp", "p", None)], [])

    assert index.get("skill", "fine") == ("curated", "skill", "p", "fine")
    assert index.get("skill", "broken") is None
    assert index.complete is False


def test_unreadable_agent_file_marks_the_index_partial(data_dir, monkeypatch):
    _agent(_curated(data_dir, "mp", "p"), "helper")
    real_read_text = Path.read_text

    def flaky(self, *args, **kwargs):
        if self.name == "helper.md":
            raise OSError("permission denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky)

    index = build_bare_name_index([("mp", "p", None)], [])

    assert index.get("agent", "helper") is None
    assert index.complete is False


def test_command_lookup_refuses_a_name_split_between_a_command_and_a_skill(data_dir):
    _command(_curated(data_dir, "mp", "p"), "ship")
    _skill(_curated(data_dir, "mp", "q"), "ship")

    index = build_bare_name_index([("mp", "p", None), ("mp", "q", None)], [])

    assert lookup_bare_name(index, None, None, "ship") is None


def test_command_lookup_accepts_a_command_and_skill_of_the_same_plugin(data_dir):
    _command(_curated(data_dir, "mp", "p"), "ship")
    _skill(_curated(data_dir, "mp", "p"), "ship")

    index = build_bare_name_index([("mp", "p", None)], [])

    assert lookup_bare_name(index, None, None, "ship") == ("curated", "skill", "p", "ship")


def test_command_lookup_refuses_an_ambiguous_command_even_with_a_unique_skill(data_dir):
    _command(_curated(data_dir, "mp", "p"), "ship")
    _command(_curated(data_dir, "mp", "q"), "ship")

    index = build_bare_name_index([("mp", "p", None), ("mp", "q", None)], [])

    assert lookup_bare_name(index, None, None, "ship") is None


def test_load_degrades_to_none_when_the_walk_fails(data_dir, monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(marketplace_item_index, "build_bare_name_index", boom)

    assert load_bare_name_index([("mp", "x", None)], []) is None


def _index(data_dir: Path) -> marketplace_item_index.BareNameIndex:
    _skill(_curated(data_dir, "mp", "wallet"), "agent-wallet")
    _agent(_curated(data_dir, "mp", "wallet"), "payer")
    _command(_curated(data_dir, "mp", "wallet"), "pay")
    _skill(_curated(data_dir, "mp", "other"), "design")
    _skill(_curated(data_dir, "mp", "a"), "dupe")
    _skill(_curated(data_dir, "mp", "b"), "dupe")
    return build_bare_name_index(
        [("mp", n, None) for n in ("wallet", "other", "a", "b")],
        [("e1", "xlsx-by-alice", "skill")],
    )


_CURATED = {"wallet", "other", "a", "b"}
_FLEA = {"xlsx-by-alice": "skill"}


def test_attribute_event_uses_the_index_for_bare_names(data_dir):
    index = _index(data_dir)

    def attribute(sk=None, sa=None, cm=None):
        return _attribute_event(_CURATED, _FLEA, set(), sk, sa, cm, "tool_use", index)

    assert attribute(sk="agent-wallet") == ("curated", "skill", "wallet", "agent-wallet")
    assert attribute(sk="xlsx-by-alice") == ("flea", "skill", "", "xlsx-by-alice")
    assert attribute(sa="payer") == ("curated", "agent", "wallet", "payer")
    assert attribute(cm="pay") == ("curated", "skill", "wallet", "pay")
    assert attribute(sk="dupe") is None
    assert attribute(sk="Bash") is None


def test_prefixed_identifier_wins_over_the_index(data_dir):
    index = _index(data_dir)

    assert _attribute_event(_CURATED, _FLEA, set(), "other:agent-wallet", None, None, "tool_use", index) == (
        "curated",
        "skill",
        "other",
        "agent-wallet",
    )


def test_incomplete_index_attributes_no_bare_names(data_dir):
    _skill(_curated(data_dir, "mp", "wallet"), "design")
    _agent(_curated(data_dir, "mp", "wallet"), "payer")
    _command(_curated(data_dir, "mp", "wallet"), "pay")

    index = build_bare_name_index([("mp", "wallet", None), ("mp", "unreadable", None)], [])

    assert index.complete is False
    assert index.get("skill", "design") == ("curated", "skill", "wallet", "design")
    assert lookup_bare_name(index, "design", None, None) is None
    assert lookup_bare_name(index, None, "payer", None) is None
    assert lookup_bare_name(index, None, None, "pay") is None


def test_incomplete_index_keeps_prefixed_attribution(data_dir):
    _skill(_curated(data_dir, "mp", "wallet"), "design")
    index = build_bare_name_index([("mp", "wallet", None), ("mp", "unreadable", None)], [])

    assert index.complete is False
    assert _attribute_event({"wallet"}, {}, set(), "design", None, None, "tool_use", index) is None
    assert _attribute_event({"wallet"}, {}, set(), "wallet:design", None, None, "tool_use", index) == (
        "curated",
        "skill",
        "wallet",
        "design",
    )


def test_attribute_event_without_index_keeps_dropping_bare_names():
    assert _attribute_event(_CURATED, _FLEA, set(), "agent-wallet", None, None, "tool_use") is None


class _FakePlugins:
    def list_distinct_names(self):
        return sorted(_CURATED)


class _FakeEntities:
    def list_approved_synthetic_types(self):
        return dict(_FLEA)


def _event(
    *,
    skill_name: str | None = None,
    subagent_type: str | None = None,
    command_name: str | None = None,
    tool_name: str | None = None,
) -> ParsedEvent:
    return ParsedEvent(
        event_uuid="u",
        parent_uuid=None,
        tool_id=None,
        event_type="tool_use",
        tool_name=tool_name,
        skill_name=skill_name,
        subagent_type=subagent_type,
        command_name=command_name,
        is_error=False,
        model=None,
        cwd=None,
        occurred_at=datetime.now(UTC),
    )


def test_marketplace_item_lookup_resolve_matches_the_rollup_attribution(data_dir, monkeypatch):
    monkeypatch.setattr(usage_lib, "marketplace_plugins_repo", lambda: _FakePlugins())
    monkeypatch.setattr(usage_lib, "store_entities_repo", lambda: _FakeEntities())
    index = _index(data_dir)
    lookup = MarketplaceItemLookup(bare_index=index)

    cases: list[dict[str, str]] = [
        {"skill_name": "agent-wallet"},
        {"skill_name": "xlsx-by-alice"},
        {"subagent_type": "payer"},
        {"command_name": "pay"},
        {"skill_name": "dupe"},
        {"skill_name": "other:agent-wallet"},
        {"tool_name": "Bash"},
    ]
    for case in cases:
        event = _event(**case)
        attributed = _attribute_event(
            _CURATED,
            _FLEA,
            set(),
            event.skill_name,
            event.subagent_type,
            event.command_name,
            event.event_type,
            index,
        )
        resolved = lookup.resolve(event)
        if attributed is None:
            assert resolved == ("builtin", "", None, None), case
        else:
            source, type_, parent, name = attributed
            assert resolved == (source, parent, name, type_), case


def test_marketplace_item_lookup_without_index_does_not_walk_disk(data_dir, monkeypatch):
    monkeypatch.setattr(usage_lib, "marketplace_plugins_repo", lambda: _FakePlugins())
    monkeypatch.setattr(usage_lib, "store_entities_repo", lambda: _FakeEntities())
    _index(data_dir)

    assert MarketplaceItemLookup().resolve(_event(skill_name="agent-wallet")) == ("builtin", "", None, None)
