"""``uv.lock`` is what ships — the pins that keep it that way.

Before this, the lock was committed but nothing read it: the image and every
CI job re-resolved ``pyproject.toml``'s ranges at build time, the daily release
cut bumped the version without re-locking, and any ``uv run``/``uv sync`` in a
worktree rewrote the stale lock — the dirty ``uv.lock`` on nearly every PR.
Now the image and CI install from the lock through one script, CI blocks a
lock that is behind pyproject, the cut re-locks, and the hooks run ``--frozen``.
Each pin below names the regression it stops.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "install-from-lock.sh"
DOCKERFILE = ROOT / "Dockerfile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
DAILY_CUT = ROOT / ".github" / "workflows" / "daily-cut.yml"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
HOOKS = [ROOT / "scripts" / "post-edit-quality.sh", ROOT / "scripts" / "typecheck-core.sh"]


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class TestOneInstallPath:
    def test_the_script_installs_from_the_lock_without_touching_it(self):
        s = _read(SCRIPT)
        assert "uv export --frozen --no-emit-project" in s, (
            "--frozen: never rewrite the lock; --no-emit-project: the project goes on top"
        )
        assert 'uv_pip_install ${NO_CACHE:+"$NO_CACHE"} --no-deps -r "$REQ"' in s
        assert 'uv_pip_install ${NO_CACHE:+"$NO_CACHE"} --no-deps .' in s, (
            "the project itself, with its deps already pinned-installed"
        )
        assert 'NO_CACHE="--no-cache"' in s
        assert 'uv pip install --system "$@"' in s and 'uv pip install --python "$INSTALL_PYTHON" "$@"' in s, (
            "system interpreter by default; INSTALL_PYTHON targets an explicit venv (the e2e jobs)"
        )
        assert os.access(SCRIPT, os.X_OK), "the Dockerfile and workflows exec it directly"

    def test_the_image_installs_through_the_script_not_the_ranges(self):
        d = _read(DOCKERFILE)
        assert "scripts/ci/install-from-lock.sh --no-dev --no-project server slack-socket telegram extraction" in d
        assert 'uv pip install --system --no-cache ".[' not in d, "range-resolving install is back in the image"
        assert "INSTALL_UV_CACHE" not in d, "the image must not keep a uv cache in its layers"
        assert "$(printf '%s' \"$EXTRA_EXTRAS\" | tr ',' ' ')" in d, (
            "the rich-image ARG must still splice in (image-rich.yml passes ',docling,embeddings')"
        )

    def test_no_workflow_resolves_from_the_ranges(self):
        # Any install of the PROJECT from its ranges — `uv pip install --system
        # ".[…]"`, `pip install -e ".[…]"`, `pip install .` — not tool installs
        # like `pip install ruff` (the advisory lint job's, not a dependency).
        project_install = re.compile(r'pip install(?: [^\n"]*)? (?:-e )?"?\.(?:\[|"|\s|$)', re.MULTILINE)
        offenders = [w.name for w in WORKFLOWS if project_install.search(_read(w))]
        assert offenders == [], (
            f"workflows re-resolving pyproject ranges instead of installing from the lock: {offenders}"
        )
        users = [w.name for w in WORKFLOWS if "scripts/ci/install-from-lock.sh" in _read(w)]
        assert {"ci.yml", "update-test-durations.yml", "e2e-docker.yml"} <= set(users), users

    def test_the_e2e_venv_jobs_install_from_the_lock_too(self):
        """They run pytest from a Python 3.11 venv; without INSTALL_PYTHON they
        fell back to `pip install -e ".[dev,server]"` and re-resolved the
        ranges (Devin Review on the lock PR)."""
        e2e = _read(ROOT / ".github" / "workflows" / "e2e-docker.yml")
        assert e2e.count("INSTALL_PYTHON=.venv/bin/python scripts/ci/install-from-lock.sh dev server") == 2
        assert "pip install -e" not in e2e


class TestTheLockCannotFallBehind:
    def test_ci_blocks_on_uv_lock_check(self):
        ci = _read(CI)
        assert "\n  lock-check:\n" in ci
        assert "run: uv lock --check" in ci
        rollup = ci[ci.index("\n  test:\n") : ci.index("\n  ejection-retest:\n")]
        assert "lock-check" in rollup.split("needs:")[1].split("\n")[0], (
            "the `test` rollup is the required check — lock-check must gate through it"
        )
        assert "needs.lock-check.result" in rollup

    def test_the_daily_cut_bumps_the_lock_in_place_and_ships_it(self):
        dc = _read(DAILY_CUT)
        assert "uv lock" not in dc, (
            "a re-lock under the runner's uv rewrites the lock header and release-cut-approve refuses the cut"
        )
        assert "scripts/release_cut.py" in dc
        assert "git add uv.lock" in dc
        assert dc.index("scripts/release_cut.py") < dc.index("git add uv.lock")

    def test_the_cut_moves_the_real_lock_to_the_new_version_and_nothing_else(self, tmp_path):
        from scripts.ci.verify_release_cut import verify
        from scripts.release_cut import main, read_pyproject_version

        for name in ("CHANGELOG.md", "pyproject.toml", "uv.lock"):
            shutil.copy(ROOT / name, tmp_path / name)
        (tmp_path / "changelog.d").mkdir()
        (tmp_path / "changelog.d" / "probe.md").write_text("### Internal\n- A probe entry.\n", encoding="utf-8")
        before = {name: _read(tmp_path / name) for name in ("CHANGELOG.md", "pyproject.toml", "uv.lock")}
        year, week, _ = datetime.now(ZoneInfo("Europe/Prague")).date().isocalendar()
        current = [int(part) for part in read_pyproject_version(before["pyproject.toml"]).split(".")]
        cut = current[2] + 1 if current[:2] == [year, week] else 0

        rc = main(
            [
                "--changelog",
                str(tmp_path / "CHANGELOG.md"),
                "--pyproject",
                str(tmp_path / "pyproject.toml"),
                "--no-server-json",
                "--version",
                f"{year}.{week}.{cut}",
                "--date",
                "2026-01-01",
            ]
        )
        assert rc == 0

        after = {name: _read(tmp_path / name) for name in before}
        new_version = read_pyproject_version(after["pyproject.toml"])
        assert f'name = "agnes-the-ai-analyst"\nversion = "{new_version}"' in after["uv.lock"], (
            "the cut bumps pyproject's version; without the lock's own version moving too its PR fails lock-check"
        )
        problems = verify("base", "head", list(before), lambda ref, path: (before if ref == "base" else after)[path])
        assert problems == [], problems

    def test_hooks_never_rewrite_the_lock(self):
        """Every non-comment `uv run` in a hook carries --frozen, whatever the
        flag order — `uv run --quiet --frozen ruff` is as good as
        `uv run --frozen --quiet ruff`."""
        for h in HOOKS:
            invocations = [ln for ln in _read(h).splitlines() if "uv run" in ln and not ln.lstrip().startswith("#")]
            assert invocations, f"{h.name}: the uv fallback is gone — was it meant to be?"
            unfrozen = [ln.strip() for ln in invocations if "--frozen" not in ln]
            assert unfrozen == [], f"{h.name}: an unfrozen `uv run` re-locks a stale lock: {unfrozen}"

    def test_the_build_backend_is_pinned_exactly(self):
        """uv.lock does not cover `[build-system] requires`; the project's own
        build (`uv build`, `uv pip install .`) fetches the backend into an
        isolated env at build time. A floating `hatchling` was the one input
        the lock left unpinned (Copilot review on the lock PR)."""
        block = re.search(r"\[build-system\]\n(.*?)\n\n", _read(ROOT / "pyproject.toml"), re.DOTALL).group(1)
        m = re.search(r'requires = \["hatchling==(\d+\.\d+\.\d+)"\]', block)
        assert m, f"[build-system] requires must pin hatchling exactly, got:\n{block}"

    def test_the_lock_records_the_current_project_version(self):
        """The class of drift the cut used to leave behind (0.95.0 in the lock,
        0.101.0 in pyproject) — checkable without uv."""
        version = re.search(r'^version\s*=\s*"([^"]+)"', _read(ROOT / "pyproject.toml"), re.MULTILINE).group(1)
        lock = _read(ROOT / "uv.lock")
        m = re.search(r'\[\[package\]\]\nname = "agnes-the-ai-analyst"\nversion = "([^"]+)"', lock)
        assert m, "the project entry is missing from uv.lock"
        assert m.group(1) == version, f"uv.lock records {m.group(1)}, pyproject.toml says {version} — run `uv lock`"

    def test_the_lock_is_in_sync_with_pyproject(self):
        """The real check, when uv is available (CI's test jobs have it)."""
        uv = shutil.which("uv")
        if not uv:
            pytest.skip("uv not on PATH")
        out = subprocess.run([uv, "lock", "--check"], cwd=ROOT, capture_output=True, text=True, check=False)
        assert out.returncode == 0, f"uv.lock is behind pyproject.toml — run `uv lock` and commit it:\n{out.stderr}"
