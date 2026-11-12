from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path

import pytest

from src.artifacts import page_settings
from src.artifacts.builder import build_from_markdown, design_header_of, page_settings_of, render_markdown
from src.artifacts.errors import DesignSystemInvalid, DesignSystemUnavailable
from src.artifacts.page_design import render_page

ROOT = Path(__file__).resolve().parents[2]
BODY = "# Title\n\nSome words.\n"
BUNDLE = json.loads((ROOT / "docs" / "examples" / "design-systems" / "exec-report.json").read_text())["bundle"]


def _header(agnes: str) -> str:
    return f"---\nagnes:\n{agnes}---\n\n{BODY}"


@pytest.mark.parametrize(
    "markdown",
    [
        _header("  font:\n    heading: comic\n    body: 7\n  width: huge\n"),
        _header("  font: serif\n  width: [wide]\n"),
        _header("  font:\n    heading: Serif\n  width: WIDE\n"),
        "---\nagnes: &a\n  width: wide\n---\n\n" + BODY,
        "---\nx: &a wide\nagnes:\n  width: *a\n---\n\n" + BODY,
        "---\nagnes:\n  width: wide\n  pad: " + "x" * 5000 + "\n---\n\n" + BODY,
        BODY,
    ],
)
def test_unknown_values_and_aliases_read_as_the_defaults(markdown):
    assert page_settings_of(markdown) == page_settings.PageSettings()


def test_known_values_keep_unknown_keys_out_of_the_way():
    found = page_settings_of(_header("  font:\n    heading: serif\n    size: 9\n  width: full\n  mode: slides\n"))
    assert found == page_settings.PageSettings(heading="serif", body="default", width="full")


def test_the_chosen_family_is_embedded_and_never_linked():
    serif = render_markdown(_header("  font:\n    body: serif\n"), None, web_editor=True, media=None).html
    default = render_markdown(BODY, None, web_editor=True, media=None).html
    assert "Source Serif 4" in serif and "Source Serif 4" not in default
    assert "Inter" in default
    for html in (serif, default):
        assert "data:font/woff2;base64," in html
        assert "/_static/fonts" not in html


def test_width_changes_the_page():
    normal = render_markdown(BODY, None, web_editor=True, media=None).html
    wide = render_markdown(_header("  width: wide\n"), None, web_editor=True, media=None).html
    assert normal != wide


def test_switch_off_renders_exactly_the_old_page():
    for markdown in (BODY, _header("  font:\n    heading: serif\n  width: wide\n")):
        off = render_markdown(markdown, None, web_editor=False, media=None)
        assert off.html == build_from_markdown(markdown).html


def test_publish_builds_with_the_one_render_function(monkeypatch):
    from app import switches
    from src.artifacts.service import ArtifactsService

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "artifact_web_editor" else real(name))
    markdown = _header("  font:\n    heading: sans\n  width: full\n")
    built, _, _ = ArtifactsService._build({"markdown": markdown}, None, media=None)
    assert built.html == render_markdown(markdown, None, web_editor=True, media=None).html


def test_the_editor_carries_a_byte_copy_of_the_typography_and_the_fonts_ship_their_licence():
    server = ROOT / "src" / "artifacts" / "typography.json"
    assert (
        server.read_bytes() == (ROOT / "web" / "src" / "features" / "artifact-editor" / "typography.json").read_bytes()
    )
    for family in page_settings.typography()["families"].values():
        folder = ROOT / "app" / "web" / "static" / "artifacts" / "fonts" / family["directory"]
        assert (folder / "OFL.txt").is_file()
        assert all((folder / face["file"]).is_file() for face in family["faces"])


def test_the_bundled_fonts_match_their_manifest():
    spec = importlib.util.spec_from_file_location("artifact_fonts", ROOT / "scripts" / "artifact_fonts.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.check() == []


def test_a_named_family_is_stored_by_key_and_embedded_alone():
    markdown = _header("  font:\n    heading: playfair-display\n    body: lato\n")
    assert page_settings_of(markdown) == page_settings.PageSettings(heading="playfair-display", body="lato")
    html = render_markdown(markdown, None, web_editor=True, media=None).html
    assert "Playfair Display" in html and "Lato" in html and "Source Serif 4" not in html
    assert "/_static/fonts" not in html


def _doc(agnes: str = "", body: str = "# Report\n\nText.\n") -> str:
    return f"---\nagnes:\n{agnes}---\n\n{body}" if agnes else body


class _Repo:
    def __init__(self, ds_id: str = "ds_test", name: str = "Test") -> None:
        self.ds_id, self.name = ds_id, name

    def get(self, ref: str):
        return {"id": self.ds_id, "name": self.name, "head_version": 1} if ref == self.ds_id else None

    def get_version(self, ds_id: str, number: int):
        return {"number": number, "bundle_key": "bundle"} if ds_id == self.ds_id and number == 1 else None


class _Store:
    def __init__(self, bundle: dict) -> None:
        self.bundle = bundle

    def get_bytes(self, key: str) -> bytes:
        return json.dumps(self.bundle).encode()


def _render(bundle: dict) -> str:
    return render_page(
        _doc("  design_system: ds_test@1\n"),
        None,
        design_systems=_Repo(),
        store=_Store(bundle),
        web_editor=True,
        media=None,
    ).html


@pytest.mark.parametrize(
    ("markdown", "kind", "ref"),
    [
        ("# x\n", "absent", None),
        ("---\ntitle: x\n---\n# x\n", "absent", None),
        ("---\ndesign_system: ds_a@1\n---\n# x\n", "absent", None),
        (_doc("  design_system: null\n"), "clear", None),
        (_doc("  design_system: ~\n"), "clear", None),
        (_doc("  design_system:\n"), "clear", None),
        (_doc("  design_system: ds_abc-1@4\n"), "replace", "ds_abc-1@4"),
        ("---\nagnes: {design_system: ds_abc@2}\n---\n# x\n", "replace", "ds_abc@2"),
    ],
)
def test_the_header_names_a_design_system_clears_it_or_says_nothing(markdown, kind, ref):
    header = design_header_of(markdown)
    assert (header.kind, header.ref) == (kind, ref)


@pytest.mark.parametrize(
    "markdown",
    [
        _doc("  design_system: brand@4\n"),
        _doc("  design_system: 'null'\n"),
        _doc("  design_system: 5\n"),
        _doc("  design_system: [ds_a@1]\n"),
        "---\nx: &a 1\nagnes:\n  design_system: ds_a@1\n---\n# x\n",
        "---\nagnes: [\n  design_system: ds_a@1\n---\n# x\n",
        "---\n" + "a: 1\n" * 2000 + "agnes:\n  design_system: ds_a@1\n---\n# x\n",
    ],
)
def test_an_explicit_design_system_the_server_cannot_read_is_refused_not_dropped(markdown):
    with pytest.raises(DesignSystemInvalid):
        design_header_of(markdown)


def test_a_light_only_design_never_brings_dark_values_and_a_dark_one_does():
    light_only = copy.deepcopy(BUNDLE)
    light_only["modes"] = {}
    light = _render(light_only)
    assert "#14284b" in light and "#0e1626" not in light
    both = _render(BUNDLE)
    assert "#14284b" in both and "#0e1626" in both


def test_design_values_cannot_inject_css_links_or_fonts():
    hostile = copy.deepcopy(BUNDLE)
    hostile["tokens"]["agnes"] = {"body-font": {"$type": "fontFamily", "$value": ["Unbundled"]}}
    hostile["tokens"]["color"]["brand"]["primary"] = {"$type": "color", "$value": "url(https://evil.example/x.png)"}
    hostile["tokens"]["color"]["text"]["primary"] = {"$type": "color", "$value": "red"}
    html = _render(hostile)
    assert "evil.example" not in html and "Unbundled" not in html
    assert not re.search(r"--fg:\s*red", html)
    clean = _render(BUNDLE)
    assert "/ds/" not in clean and "fonts.googleapis" not in clean and "/_static/fonts" not in clean


def test_only_bundled_families_reach_the_page_and_an_explicit_choice_wins():
    html = _render(BUNDLE)
    assert "Source Serif 4" in html and "Inter" in html
    unbundled = copy.deepcopy(BUNDLE)
    unbundled["tokens"]["font"]["family"]["heading"]["$value"] = ["Totally Unbundled", "serif"]
    plain = _render(unbundled)
    assert "Totally Unbundled" not in plain and "Source Serif 4" not in plain
    explicit = render_page(
        _doc("  design_system: ds_test@1\n  font:\n    heading: sans\n"),
        None,
        design_systems=_Repo(),
        store=_Store(BUNDLE),
        web_editor=True,
        media=None,
    ).html
    assert "Source Serif 4" not in explicit


def test_a_header_that_names_a_design_system_is_refused_when_the_systems_cannot_be_read():
    with pytest.raises(DesignSystemUnavailable):
        render_page(
            _doc("  design_system: ds_test@1\n"), None, design_systems=None, store=None, web_editor=True, media=None
        )
