"""GET /api/whats-new -- the product changelog of the running build, as JSON.

Same parse as the /whats-new web page (app/whats_new.py); this endpoint just
serializes it for a non-browser caller (chiefly `agnes changelog`).
"""

from __future__ import annotations

import pytest

from app import whats_new


def _version(version, date=None, sections=None, is_build=False):
    v = whats_new.Version(version=version, date=date)
    v.sections = sections or []
    # `Version.is_build` is derived from `version == BUILD_VERSION`, so a
    # caller wanting the pseudo-version passes `whats_new.BUILD_VERSION`.
    assert v.is_build == is_build
    return v


def _section(name, entries):
    s = whats_new.Section(name=name)
    s.entries = entries
    return s


def _entry(headline, detail="", breaking=False):
    return whats_new.Entry(headline_md=headline, detail_md=detail, breaking=breaking)


@pytest.fixture
def auth_headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def test_whats_new_returns_versions_newest_first(seeded_app, auth_headers, monkeypatch):
    versions = [
        _version("1.3.0", "2026-09-23", [_section("Added", [_entry("A new thing.", "Detail.")])]),
        _version("1.2.0", "2026-09-10", [_section("Fixed", [_entry("A fix.")])]),
    ]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert [v["version"] for v in data["versions"]] == ["1.3.0", "1.2.0"]
    assert data["versions"][0]["sections"][0]["entries"][0] == {
        "headline": "A new thing.",
        "detail": "Detail.",
        "breaking": False,
        "headline_html": "<p>A new thing.</p>\n",
        "detail_html": "<p>Detail.</p>\n",
    }


def test_whats_new_requires_auth(seeded_app, monkeypatch):
    monkeypatch.setattr(whats_new, "load_versions", list)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)
    r = seeded_app["client"].get("/api/whats-new")
    assert r.status_code in (401, 403)


def test_whats_new_prepends_pending_build_fragments(seeded_app, auth_headers, monkeypatch):
    build = _version(whats_new.BUILD_VERSION, None, [_section("Added", [_entry("Unshipped change.")])], is_build=True)
    released = [_version("1.2.0", "2026-09-10", [])]
    monkeypatch.setattr(whats_new, "load_versions", lambda: released)
    monkeypatch.setattr(whats_new, "load_build", lambda: build)

    r = seeded_app["client"].get("/api/whats-new", headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["versions"][0]["is_build"] is True
    assert data["versions"][0]["version"] == whats_new.BUILD_VERSION
    assert data["versions"][1]["version"] == "1.2.0"


def test_whats_new_limit_caps_returned_versions(seeded_app, auth_headers, monkeypatch):
    versions = [_version(f"1.{i}.0", f"2026-09-{10 + i:02d}", []) for i in range(10, 0, -1)]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", params={"limit": 3}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["versions"]) == 3


def test_whats_new_default_limit_is_five(seeded_app, auth_headers, monkeypatch):
    versions = [_version(f"1.{i}.0", None, []) for i in range(20, 0, -1)]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["versions"]) == 5


def test_whats_new_limit_is_capped_at_twenty(seeded_app, auth_headers, monkeypatch):
    monkeypatch.setattr(whats_new, "load_versions", list)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)
    r = seeded_app["client"].get("/api/whats-new", params={"limit": 500}, headers=auth_headers)
    assert r.status_code == 422  # ge/le on the Query param rejects out-of-range


def test_whats_new_since_excludes_older_and_equal_versions(seeded_app, auth_headers, monkeypatch):
    versions = [
        _version("1.4.0", None, []),
        _version("1.3.0", None, []),
        _version("1.2.0", None, []),
        _version("1.1.0", None, []),
    ]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", params={"since": "1.2.0", "limit": 20}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert [v["version"] for v in r.json()["versions"]] == ["1.4.0", "1.3.0"]


def test_whats_new_since_strips_build_local_segment(seeded_app, auth_headers, monkeypatch):
    """`since` accepts a CLI version with the PEP 440 local build stamp
    (`X.Y.Z+YYYY.MM.NNN`) — the same shape `agnes --version` reports."""
    versions = [_version("1.3.0", None, []), _version("1.2.0", None, [])]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get(
        "/api/whats-new", params={"since": "1.2.0+2026.09.123", "limit": 20}, headers=auth_headers
    )
    assert r.status_code == 200, r.text
    assert [v["version"] for v in r.json()["versions"]] == ["1.3.0"]


def test_whats_new_since_always_includes_pending_build(seeded_app, auth_headers, monkeypatch):
    """The __build__ pseudo-version (this build's unshipped changelog.d/
    fragments) is always newer than any released version, so it survives
    any `since` filter."""
    build = _version(whats_new.BUILD_VERSION, None, [], is_build=True)
    released = [_version("9.9.9", None, [])]
    monkeypatch.setattr(whats_new, "load_versions", lambda: released)
    monkeypatch.setattr(whats_new, "load_build", lambda: build)

    r = seeded_app["client"].get("/api/whats-new", params={"since": "9.9.9", "limit": 20}, headers=auth_headers)
    assert r.status_code == 200, r.text
    versions = r.json()["versions"]
    assert [v["version"] for v in versions] == [whats_new.BUILD_VERSION]


def test_whats_new_invalid_since_is_a_client_error(seeded_app, auth_headers, monkeypatch):
    monkeypatch.setattr(whats_new, "load_versions", list)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", params={"since": "not-a-version"}, headers=auth_headers)
    assert r.status_code == 422, r.text
    assert "not-a-version" in r.json()["detail"]


def test_whats_new_since_excludes_unparseable_historical_labels(seeded_app, auth_headers, monkeypatch):
    """A released version whose OWN label doesn't parse (a handful of very
    old, pre-semver changelog entries) is dropped from a `since`-filtered
    result rather than guessed at via string comparison — it never appears
    on either side of the cut."""
    versions = [
        _version("1.3.0", None, []),
        _version("not-semver-legacy", None, []),
        _version("1.1.0", None, []),
    ]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", params={"since": "1.1.0", "limit": 20}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert [v["version"] for v in r.json()["versions"]] == ["1.3.0"]


def test_whats_new_running_version_strips_build_stamp(seeded_app, auth_headers, monkeypatch):
    monkeypatch.setattr(whats_new, "load_versions", list)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)
    monkeypatch.setenv("AGNES_VERSION", "1.3.0+2026.09.123")

    r = seeded_app["client"].get("/api/whats-new", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["running_version"] == "1.3.0"


def test_whats_new_since_without_limit_returns_every_newer_version(seeded_app, auth_headers, monkeypatch):
    """A long upgrade gap must not be cut at the 20-version cap."""
    versions = [_version(f"1.{i}.0", None, []) for i in range(30, 0, -1)]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", params={"since": "1.1.0"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["versions"]) == 29


def test_whats_new_empty_since_is_a_client_error(seeded_app, auth_headers, monkeypatch):
    monkeypatch.setattr(whats_new, "load_versions", list)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new", params={"since": ""}, headers=auth_headers)
    assert r.status_code == 422, r.text


def test_whats_new_page_returns_one_page_with_its_position(seeded_app, auth_headers, monkeypatch):
    versions = [
        _version(f"1.{n}.0", sections=[_section("Fixed", [_entry("A <script>x</script> fix.")])])
        for n in range(25, 0, -1)
    ]
    monkeypatch.setattr(whats_new, "load_versions", lambda: versions)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)

    r = seeded_app["client"].get("/api/whats-new?page=3", headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data["page"], data["total_pages"]) == (3, 3)
    assert [v["version"] for v in data["versions"]] == ["1.5.0", "1.4.0", "1.3.0", "1.2.0", "1.1.0"]
    assert "<script>" not in data["versions"][0]["sections"][0]["entries"][0]["headline_html"]


def test_whats_new_page_cannot_be_combined_with_limit(seeded_app, auth_headers, monkeypatch):
    monkeypatch.setattr(whats_new, "load_versions", list)
    monkeypatch.setattr(whats_new, "load_build", lambda: None)
    r = seeded_app["client"].get("/api/whats-new?page=1&limit=3", headers=auth_headers)
    assert r.status_code == 422
