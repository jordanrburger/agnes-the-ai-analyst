"""/whats-new — the product changelog of the running build.

Parser (`app/whats_new.py`) over the bundled CHANGELOG.md + changelog.d/
fragments, and the page and entry points that expose it.
"""

from pathlib import Path

import pytest

from app import whats_new

SAMPLE = """\
# Changelog

## [Unreleased]

### Added

## [1.3.0] - 2026-09-23

### Added
- **Data apps declare their packages.** A hosted app's
  `tables.json` grew a key.
- **A skill walks the hand-off** from a data app into
  the analyst's session.
- `GET /api/x` accepts paging. Older callers are unchanged.

### Internal
- **Refactor nobody sees.** Detail.

### Removed
- **BREAKING** **The kind picker is gone.** Use the category.

### Fixed
- **Capture works on an agent PAT.**
- **A persona keeps its sibling's record.**

## [0.79.0] - 2026-08-05### Added
- **A change under a glued heading.**

### Internal (home + news work)
- **Qualified internal note.**

### Internal — risk-accepted by design
- **Another internal note.**

### Fixed — follow-up
- **A qualified fix.**

## [0.11.4] — 2026-04-27

### Changed
- Plain bullet with no bold lead.
"""


def test_parse_skips_unreleased_and_hidden_sections():
    versions = whats_new.parse(SAMPLE)
    assert [v.version for v in versions] == ["1.3.0", "0.79.0", "0.11.4"]
    assert versions[2].date == "2026-04-27"  # em-dash header of older releases
    names = [s.name for s in versions[0].sections]
    assert "Internal" not in names
    assert names == ["Added", "Removed", "Fixed"]


def test_glued_heading_and_qualified_sections():
    """Historical headings glue the first section onto the version line and
    qualify section names; neither may drop changes or leak Internal notes."""
    v = whats_new.parse(SAMPLE)[1]
    assert v.version == "0.79.0" and v.date == "2026-08-05"
    by_name = {s.name: [e.headline_md for e in s.entries] for s in v.sections}
    assert by_name == {
        "Added": ["A change under a glued heading."],
        "Fixed": ["A qualified fix."],
    }


@pytest.mark.parametrize(
    "text, headline",
    [
        ("**BREAKING** **The picker is gone.** Use it.", "The picker is gone."),
        ("**BREAKING:** **The flag is gone.** More.", "The flag is gone."),
        ("**BREAKING (UI):** demo content removed. More.", "Demo content removed."),
        ("**BREAKING (admin API): the route moved.** Detail.", "The route moved."),
    ],
)
def test_every_breaking_marker_spelling_is_labelled(text, headline):
    entry = whats_new._split_entry(text)
    assert entry.breaking
    assert entry.headline_md == headline


@pytest.mark.parametrize(
    "text",
    ["**BREAKING-adjacent: a security fix.** More.", "**BREAKING-revert: auto-membership is opt-in**"],
)
def test_breaking_hyphenated_words_are_not_breaking(text):
    entry = whats_new._split_entry(text)
    assert not entry.breaking
    assert entry.headline_md.startswith("BREAKING-")


def test_bullets_before_the_first_heading_become_overview():
    text = """## [0.54.0] — 2026-05-12Activity Center build.

Five surfaces:

- **Audit log** — server-side actions.
- **Telemetry** — invocations.

### Added — Unified Activity page
- **One page.**

### Internal
- **Hidden.**
"""
    v = whats_new.parse(text)[0]
    by_name = {s.name: [e.headline_md for e in s.entries] for s in v.sections}
    assert by_name == {"Overview": ["Audit log…", "Telemetry…"], "Added": ["One page."]}


def test_internal_only_release_is_kept_without_sections():
    text = "## [0.83.74] - 2026-08-18\n\n### Internal\n- **Refactor.**\n"
    [v] = whats_new.parse(text)
    assert v.version == "0.83.74" and v.sections == []


def test_bold_lead_is_headline_and_rest_is_detail():
    added = whats_new.parse(SAMPLE)[0].sections[0].entries
    assert added[0].headline_md == "Data apps declare their packages."
    assert added[0].detail_md == "A hosted app's\n`tables.json` grew a key."
    # A lead that stops mid-sentence is marked as continuing.
    assert added[1].headline_md == "A skill walks the hand-off…"
    # No bold lead: the first sentence stands in for it.
    assert added[2].headline_md == "`GET /api/x` accepts paging."
    assert added[2].detail_md == "Older callers are unchanged."


def test_breaking_flag_and_fixes_section():
    v = whats_new.parse(SAMPLE)[0]
    removed = next(s for s in v.sections if s.name == "Removed")
    assert removed.is_removed
    assert removed.entries[0].breaking
    assert removed.entries[0].headline_md == "The kind picker is gone."
    fixed = next(s for s in v.sections if s.name == "Fixed")
    assert len(fixed.entries) == 2


def test_base_version_drops_build_stamp():
    assert whats_new.base_version("1.3.0+2026.09.36006967932") == "1.3.0"
    assert whats_new.base_version("1.3.0") == "1.3.0"
    assert whats_new.base_version("dev") == "dev"


def test_fragments_become_this_build(tmp_path: Path):
    (tmp_path / "README.md").write_text("### Added\n- **Not a fragment.**\n")
    (tmp_path / "a.md").write_text("### Added\n- **One.** Detail.\n")
    (tmp_path / "b.md").write_text("### Added\n- **Two.**\n\n### Fixed\n- **Three.**\n")
    build = whats_new.load_build(tmp_path)
    assert build is not None and build.is_build
    by_name = {s.name: [e.headline_md for e in s.entries] for s in build.sections}
    assert by_name == {"Added": ["One.", "Two."], "Fixed": ["Three."]}


def test_no_fragments_means_no_build_block(tmp_path: Path):
    (tmp_path / "README.md").write_text("docs")
    assert whats_new.load_build(tmp_path) is None


def test_bundled_changelog_parses():
    """The real file must keep parsing — a format drift would empty the page."""
    versions = whats_new.load_versions()
    assert len(versions) > 100
    assert sum(1 for v in versions if v.sections) > 100


@pytest.fixture
def client(seeded_app):
    c = seeded_app["client"]
    c.cookies.set("access_token", seeded_app["viewer_token"])
    return c


def test_page_renders_for_any_user(client, monkeypatch):
    monkeypatch.setenv("AGNES_VERSION", "1.3.0+2026.09.7")
    resp = client.get("/whats-new")
    assert resp.status_code == 200
    body = resp.text
    assert "What's new" in body
    assert "build 2026.09.7" in body
    assert 'class="wn-version"' in body


def test_entry_points_link_the_page(client):
    body = client.get("/whats-new").text
    assert 'role="menuitem" href="/whats-new"' in body
    assert '"href": "/whats-new"' in body.split('id="agnes-search-pages">', 1)[1].split("</script>", 1)[0]
    # Footer build slot is a link to the page.
    footer = Path("app/web/templates/_footer.html").read_text()
    assert '<a class="site-footer__build" href="/whats-new"' in footer


def test_long_release_hides_changes_past_the_preview(client, monkeypatch):
    """A release shows its first PREVIEW_ENTRIES changes; the rest sit behind
    one "Show N more" button (CSS hides `.wn-over` until it is clicked)."""
    monkeypatch.setenv("AGNES_VERSION", whats_new.load_versions()[0].version)
    body = client.get("/whats-new").text
    long_release = next(
        v for v in whats_new.load_versions()
        if v.entry_count > whats_new.PREVIEW_ENTRIES
    )
    hidden = long_release.entry_count - whats_new.PREVIEW_ENTRIES
    if whats_new.load_versions().index(long_release) < 9:  # on page 1
        assert f"Show {hidden} more" in body
    assert "data-wn-more" in body
    assert "wn-over" in body
    assert "Your version" in body
