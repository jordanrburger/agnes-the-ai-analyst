"""The build-time version stamp must order correctly, or the CLI stops upgrading.

`agnes self-upgrade` installs only when the server's wheel version is strictly
newer than the installed one. Every assertion here is about that comparison
holding for the versions this stamper produces — a stamp that orders wrongly
does not fail a build, it silently freezes every analyst's CLI (#2330).
"""

from __future__ import annotations

import pytest
from packaging.version import Version

from scripts.ci.stamp_build_version import StampError, stamp_pyproject, stamped_version


class TestOrdering:
    """The properties `cli/update_check.py::_version_lt` relies on."""

    def test_a_later_build_in_the_same_month_is_newer(self):
        assert Version(stamped_version("0.101.0", "2026.09.123")) < Version(stamped_version("0.101.0", "2026.09.124"))

    def test_the_month_outranks_a_reset_build_number(self):
        # release.yml derives N from tags matching the current YYYY.MM, so N
        # restarts at 1 every month. Without the month in the id, build 1 of
        # October would look older than build 500 of September.
        assert Version(stamped_version("0.101.0", "2026.09.500")) < Version(stamped_version("0.101.0", "2026.10.1"))

    def test_a_release_cut_outranks_every_build_of_the_previous_version(self):
        assert Version(stamped_version("0.101.0", "2026.09.999")) < Version("0.102.0")

    def test_the_first_stamped_build_is_newer_than_the_bare_base(self):
        # An analyst installed from a pre-stamp wheel; the next build must
        # still read as an upgrade.
        assert Version("0.101.0") < Version(stamped_version("0.101.0", "2026.09.1"))

    def test_a_server_rollback_never_reads_as_an_upgrade(self):
        # Directionality matters: `!=` here would prompt a downgrade.
        assert not Version(stamped_version("0.101.0", "2026.09.124")) < Version(
            stamped_version("0.101.0", "2026.09.123")
        )

    def test_the_same_build_is_not_an_upgrade(self):
        v = stamped_version("0.101.0", "2026.09.123")
        assert not Version(v) < Version(v)


class TestCanonicalForm:
    def test_the_stamp_is_spelled_the_way_the_wheel_filename_spells_it(self):
        v = stamped_version("1.3.0", "2026.09.36912345678")
        assert v == "1.3.0+2026.9.36912345678"
        assert v == str(Version(v))

    def test_a_two_digit_month_is_unchanged(self):
        assert stamped_version("1.4.0", "2026.10.37387623537") == "1.4.0+2026.10.37387623537"


class TestRefusals:
    def test_a_malformed_build_id_is_refused_rather_than_stamped(self):
        # A stamp that builds but orders wrongly is worse than a failed build:
        # it fails silently, months later, on someone else's laptop.
        for bad in ["2026.09", "abc", "", "2026-09-123", "v2026.09.1", "2026.9.1"]:
            with pytest.raises(StampError):
                stamped_version("0.101.0", bad)

    def test_stamping_twice_is_refused(self):
        once = stamped_version("0.101.0", "2026.09.123")
        with pytest.raises(StampError):
            stamped_version(once, "2026.09.124")


class TestPyprojectRewrite:
    def _write(self, tmp_path, body):
        p = tmp_path / "pyproject.toml"
        p.write_text(body, encoding="utf-8")
        return p

    def test_it_rewrites_the_project_version_in_place(self, tmp_path):
        p = self._write(tmp_path, '[project]\nname = "agnes"\nversion = "0.101.0"\n')
        assert stamp_pyproject(p, "2026.09.123") == "0.101.0+2026.9.123"
        assert 'version = "0.101.0+2026.9.123"' in p.read_text(encoding="utf-8")

    def test_it_touches_only_the_first_version_key(self, tmp_path):
        # A dependency pin or a tool table further down must survive untouched.
        p = self._write(
            tmp_path,
            '[project]\nversion = "0.101.0"\n\n[tool.thing]\nversion = "1.2.3"\n',
        )
        stamp_pyproject(p, "2026.09.123")
        text = p.read_text(encoding="utf-8")
        assert 'version = "0.101.0+2026.9.123"' in text
        assert 'version = "1.2.3"' in text

    def test_a_file_without_a_version_key_is_refused(self, tmp_path):
        p = self._write(tmp_path, '[project]\nname = "agnes"\n')
        with pytest.raises(StampError):
            stamp_pyproject(p, "2026.09.123")


class TestCli:
    def test_base_prints_without_writing(self, tmp_path, capsys):
        from scripts.ci.stamp_build_version import main

        untouched = tmp_path / "pyproject.toml"
        untouched.write_text('[project]\nversion = "0.101.0"\n', encoding="utf-8")
        assert main(["--build-id", "2026.09.123", "--base", "0.9.0", "--pyproject", str(untouched)]) == 0
        assert capsys.readouterr().out.strip() == "0.9.0+2026.9.123"
        # CI labels the image from this; it must never rewrite the tree it reads.
        assert 'version = "0.101.0"' in untouched.read_text(encoding="utf-8")

    def test_a_bad_build_id_exits_nonzero(self, tmp_path, capsys):
        from scripts.ci.stamp_build_version import main

        assert main(["--build-id", "nope", "--base", "0.9.0"]) == 1
        assert "error:" in capsys.readouterr().err


class TestItRefusesToStampTheWrongKey:
    """The rewrite is textual and assumes `[project]` comes first. It must
    verify that assumption against a real parser rather than trust it — a
    wrong stamp ships a version that has nothing to do with the wheel."""

    def test_a_table_moved_above_project_is_refused(self, tmp_path):
        p = tmp_path / "pyproject.toml"
        p.write_text(
            '[tool.other]\nversion = "9.9.9"\n\n[project]\nversion = "0.101.0"\n',
            encoding="utf-8",
        )
        with pytest.raises(StampError, match="refusing to stamp the wrong key"):
            stamp_pyproject(p, "2026.09.123")
        assert 'version = "9.9.9"' in p.read_text(encoding="utf-8")

    def test_a_file_with_no_project_table_is_refused(self, tmp_path):
        p = tmp_path / "pyproject.toml"
        p.write_text('[tool.other]\nversion = "9.9.9"\n', encoding="utf-8")
        with pytest.raises(StampError, match=r"no \[project\].version"):
            stamp_pyproject(p, "2026.09.123")

    def test_the_real_repo_pyproject_still_satisfies_the_assumption(self, tmp_path):
        # Guards the ordering assumption against a future edit to the real file.
        import shutil

        p = tmp_path / "pyproject.toml"
        shutil.copy("pyproject.toml", p)
        assert stamp_pyproject(p, "2026.09.123").endswith("+2026.9.123")


class TestOrderingAcrossChannels:
    """An analyst has ONE CLI install and points it at whichever instance they
    are using. So the versions different channels advertise have to be
    commensurate: a build id whose magnitude depends on the channel
    (`release.yml`'s monthly counter vs a variant's Unix timestamp) makes a
    CLI installed from one channel outrank every later build of another, and
    it silently stops upgrading. Every workflow therefore derives N from the
    same source — the built commit's timestamp."""

    STABLE = "2026.09.48123456789"  # release.yml, a later run
    RICH = "2026.09.48123456000"  # image-rich.yml, an earlier run

    def test_a_later_stable_build_outranks_an_earlier_variant_build(self):
        assert Version(stamped_version("0.101.0", self.RICH)) < Version(
            stamped_version("0.101.0", self.STABLE)
        )

    def test_a_later_variant_build_outranks_an_earlier_stable_build(self):
        assert Version(stamped_version("0.101.0", "2026.09.1789570000")) < Version(
            stamped_version("0.101.0", "2026.09.1789580000")
        )

    def test_a_monthly_counter_would_have_broken_this(self):
        # The regression guard: N in the hundreds (a monthly counter) against
        # N in the billions (a timestamp) compares the wrong way round, which
        # is exactly why no workflow may use a counter for the stamp.
        counter_style = stamped_version("0.101.0", "2026.09.125")
        timestamp_style = stamped_version("0.101.0", "2026.09.48123456789")
        assert Version(timestamp_style) > Version(counter_style)


class TestWhyNotTheCommitTimestamp:
    """An earlier version of this used the built commit's Unix timestamp as N.
    It is author-controlled metadata with one-second resolution, so it is
    neither unique nor monotonic — and this repository's own first-parent
    history contains both failure modes. Both make a NEWER build advertise a
    version that is not strictly greater, which is precisely the condition
    under which `agnes self-upgrade` does nothing (`cli/update_check.py`)."""

    def test_two_commits_sharing_a_timestamp_produce_no_upgrade(self):
        # Real: two first-parent commits on main both carry 1788873905.
        same = stamped_version("0.101.0", "2026.09.1788873905")
        assert not Version(same) < Version(same)

    def test_a_commit_older_than_its_parent_produces_a_downgrade(self):
        # Real: ebfb8d690 (1789478468) is 237s EARLIER than its parent
        # 19fcbabb6 (1789478705). The child is the newer build.
        parent = stamped_version("0.101.0", "2026.09.1789478705")
        child = stamped_version("0.101.0", "2026.09.1789478468")
        assert not Version(parent) < Version(child), (
            "the newer build must not advertise an older version — this is why "
            "the build id is the Actions run id, not the commit timestamp"
        )

    def test_run_ids_do_not_have_either_problem(self):
        earlier = stamped_version("0.101.0", "2026.09.48123456000")
        later = stamped_version("0.101.0", "2026.09.48123456001")
        assert Version(earlier) < Version(later)
