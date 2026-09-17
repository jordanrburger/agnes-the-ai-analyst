"""The content gate behind automatic release-cut approval.

`release-cut-approve.yml` approves the daily cut without a human, so what this
module refuses is the whole security boundary. Its first version allowed any
content in an allowed PATH — and `pyproject.toml` and `uv.lock` are both
allowed, because a cut legitimately bumps the version in them. A writer who
force-pushed the open `release-cut/vX.Y.Z` branch could therefore keep the PR
bot-authored, keep every path inside the allowlist, and add a dependency
(Devin finding, CWE-863).

The attack tests below are the point of this file. The happy path is the easy
part; what matters is that a diff which merely *looks* like a cut is refused.
"""

from __future__ import annotations

from scripts.ci.verify_release_cut import verify

BASE_PYPROJECT = """\
[project]
name = "agnes-the-ai-analyst"
version = "0.101.0"
dependencies = [
    "fastapi",
    "duckdb",
]

[tool.agnes]
released_changelog_sha256 = "aaaa"
"""

CUT_PYPROJECT = BASE_PYPROJECT.replace('version = "0.101.0"', 'version = "0.102.0"').replace(
    'released_changelog_sha256 = "aaaa"', 'released_changelog_sha256 = "bbbb"'
)

BASE_SERVER = '{"name": "agnes", "version": "0.101.0", "remotes": []}'
CUT_SERVER = '{"name": "agnes", "version": "0.102.0", "remotes": []}'

BASE_LOCK = """\
[[package]]
name = "agnes-the-ai-analyst"
version = "0.101.0"

[[package]]
name = "fastapi"
version = "0.120.0"
sdist = { url = "https://files.pythonhosted.org/fastapi.tar.gz", hash = "sha256:abc" }
"""

CUT_LOCK = BASE_LOCK.replace(
    'name = "agnes-the-ai-analyst"\nversion = "0.101.0"',
    'name = "agnes-the-ai-analyst"\nversion = "0.102.0"',
)


def reader(base_files: dict[str, str], head_files: dict[str, str]):
    def read(ref: str, path: str) -> str | None:
        return (base_files if ref == "BASE" else head_files).get(path)

    return read


def check(base_files, head_files, changed):
    return verify("BASE", "HEAD", changed, reader(base_files, head_files))


BASE = {
    "pyproject.toml": BASE_PYPROJECT,
    "server.json": BASE_SERVER,
    "uv.lock": BASE_LOCK,
    "changelog.d/a.md": "### Fixed\n- x\n",
    "CHANGELOG.md": "# Changelog\n",
}
CUT = {
    "pyproject.toml": CUT_PYPROJECT,
    "server.json": CUT_SERVER,
    "uv.lock": CUT_LOCK,
    "CHANGELOG.md": "# Changelog\n\n## [0.102.0]\n- x\n",
}
CHANGED = ["CHANGELOG.md", "pyproject.toml", "server.json", "uv.lock", "changelog.d/a.md"]


class TestARealCutPasses:
    def test_the_genuine_article_is_accepted(self):
        assert check(BASE, CUT, CHANGED) == []


class TestTheAttacksItExistsToStop:
    """Each of these keeps every path inside the allowlist."""

    def test_a_dependency_added_to_pyproject_is_refused(self):
        head = dict(CUT)
        head["pyproject.toml"] = CUT_PYPROJECT.replace('    "duckdb",', '    "duckdb",\n    "evil-package",')
        problems = check(BASE, head, CHANGED)
        assert any("differs beyond the version line" in p for p in problems), problems

    def test_a_repointed_lock_entry_is_refused(self):
        head = dict(CUT)
        head["uv.lock"] = CUT_LOCK.replace(
            "https://files.pythonhosted.org/fastapi.tar.gz", "https://evil.example.com/x.tar.gz"
        )
        problems = check(BASE, head, CHANGED)
        assert any("uv.lock" in p for p in problems), problems

    def test_a_tampered_lock_hash_is_refused(self):
        head = dict(CUT)
        head["uv.lock"] = CUT_LOCK.replace("sha256:abc", "sha256:deadbeef")
        assert any("uv.lock" in p for p in check(BASE, head, CHANGED)), "hash change slipped through"

    def test_a_source_file_is_refused(self):
        head = dict(CUT)
        head["app/main.py"] = "print('hi')\n"
        problems = check(BASE, head, [*CHANGED, "app/main.py"])
        assert any("never touches" in p for p in problems), problems

    def test_an_edit_to_the_approving_workflow_is_refused(self):
        head = dict(CUT)
        problems = check(BASE, head, [*CHANGED, ".github/workflows/release-cut-approve.yml"])
        assert any("never touches" in p for p in problems), problems

    def test_a_fragment_that_is_added_rather_than_deleted_is_refused(self):
        head = dict(CUT)
        head["changelog.d/a.md"] = "### Fixed\n- still here\n"
        problems = check(BASE, head, CHANGED)
        assert any("only deletes fragments" in p for p in problems), problems

    def test_server_json_gaining_a_field_is_refused(self):
        head = dict(CUT)
        head["server.json"] = '{"name": "agnes", "version": "0.102.0", "remotes": [], "x": 1}'
        problems = check(BASE, head, CHANGED)
        assert any("beyond the version field" in p for p in problems), problems


class TestVersionTransition:
    def test_a_version_that_does_not_move_is_refused(self):
        head = dict(CUT)
        head["pyproject.toml"] = BASE_PYPROJECT.replace(
            'released_changelog_sha256 = "aaaa"', 'released_changelog_sha256 = "bbbb"'
        )
        head["server.json"] = BASE_SERVER
        problems = check(BASE, head, CHANGED)
        assert any("must move up" in p for p in problems), problems

    def test_a_downgrade_is_refused(self):
        head = dict(CUT)
        head["pyproject.toml"] = BASE_PYPROJECT.replace('version = "0.101.0"', 'version = "0.100.0"')
        head["server.json"] = '{"name": "agnes", "version": "0.100.0", "remotes": []}'
        problems = check(BASE, head, CHANGED)
        assert any("must move up" in p for p in problems), problems

    def test_server_json_disagreeing_with_pyproject_is_refused(self):
        head = dict(CUT)
        head["server.json"] = '{"name": "agnes", "version": "9.9.9", "remotes": []}'
        problems = check(BASE, head, CHANGED)
        assert any("does not match pyproject" in p for p in problems), problems


class TestItMustActuallyBeACut:
    """The per-file rules only fire when that file changed, so without an
    explicit shape requirement a diff that touches nothing dangerous passes by
    vacuity — and gets approved as a release cut."""

    def test_an_empty_diff_is_refused(self):
        problems = check(BASE, BASE, [])
        assert any("empty diff" in p for p in problems), problems

    def test_a_changelog_only_diff_is_refused(self):
        head = dict(BASE)
        head["CHANGELOG.md"] = "# Changelog\n\nanything at all\n"
        problems = check(BASE, head, ["CHANGELOG.md"])
        assert any("does not change pyproject.toml" in p for p in problems), problems

    def test_deleting_fragments_without_a_bump_is_refused(self):
        head = {k: v for k, v in BASE.items() if k != "changelog.d/a.md"}
        problems = check(BASE, head, ["changelog.d/a.md"])
        assert any("does not change pyproject.toml" in p for p in problems), problems

    def test_a_version_only_diff_is_refused(self):
        """Bumping the three version fields and nothing else is not a cut: a
        cut always renames `## [Unreleased]`, so CHANGELOG.md always moves."""
        head = dict(BASE)
        head["pyproject.toml"] = CUT_PYPROJECT
        head["server.json"] = CUT_SERVER
        head["uv.lock"] = CUT_LOCK
        problems = check(BASE, head, ["pyproject.toml", "server.json", "uv.lock"])
        assert any("does not change CHANGELOG.md" in p for p in problems), problems

    def test_a_cut_with_no_fragments_to_delete_is_still_accepted(self):
        """Fragment deletions are expected but not required — content that
        came from inline `[Unreleased]` bullets leaves none to delete."""
        base = {k: v for k, v in BASE.items() if k != "changelog.d/a.md"}
        head = {k: v for k, v in CUT.items()}
        problems = check(base, head, ["CHANGELOG.md", "pyproject.toml", "server.json", "uv.lock"])
        assert problems == [], problems
