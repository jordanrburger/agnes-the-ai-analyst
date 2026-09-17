### Fixed
- **`agnes update` no longer stops upgrading analysts when a release cut is
  late.** `agnes self-upgrade` installs only when the server's wheel version is
  strictly newer than the installed one, and that version moved only when a
  human approved the daily release-cut PR. A cut PR is authored by
  `github-actions[bot]`, which `devin-clean-approves.yml` excludes by design,
  so one sat unapproved for nine days (#2330) while every push to `main` kept
  publishing a newer wheel under the same version: the SessionStart hook ran,
  found `installed == latest`, and silently did nothing for nine days of CLI
  changes. `release.yml` now appends the CalVer build id it already claims to
  the package version as a PEP 440 local segment before `uv build`
  (`0.101.0+2026.09.124`, via `scripts/ci/stamp_build_version.py` and the
  Dockerfile's `AGNES_BUILD_ID`), so the wheel is strictly newer on every push
  and a late cut is only a documentation delay. `pyproject.toml` still owns the
  product version a human chooses, a real cut still outranks every build of the
  previous version, and a server rollback still never prompts a downgrade.
  Every workflow that publishes an image stamps — release, rich and
  keboola-deploy — all deriving the build number from the same source, the
  Actions run id, so a CLI installed from one channel still sees a later build
  of another as an upgrade. (Not the commit timestamp: it is author-controlled
  and this repository's history already contains both a duplicate and a
  decrease along first-parent, either of which would freeze the upgrade.) A plain local `docker build` does not
  stamp.
- **The generated CLI installer announces the real version instead of `dev`.**
  `GET /cli/install.sh` validated `AGNES_VERSION` against an allowlist with no
  `+` in it, so every build-stamped version failed it and silently fell back to
  the literal string `dev`.

- **`agnes self-upgrade` compares stamped versions correctly even where
  `packaging` is not installed.** The comparison prefers
  `packaging.version.Version` and fell back to splitting on `.` and `int()`-ing
  every part — which raises on the `+` of a stamped version and returned
  "not newer". `packaging` was not a core dependency of the CLI wheel, so an
  isolated `uv tool install` hit that fallback and would have stopped
  upgrading forever: the exact failure the stamp exists to prevent, through a
  different door. The fallback now understands the local segment, and
  `packaging` is a core dependency so the precise PEP 440 path is the one that
  normally runs.

### Changed
- **A release cut can no longer be frozen by one nobody approved.**
  `daily-cut.yml` skips while any open PR carries the `release-cut` label, so a
  single unapproved cut used to block every following one indefinitely — 137
  fragments were stacked up behind #2330. An open cut older than three days is
  now closed by the next scheduled run, which cuts fresh on current `main`.
  Nothing is lost: its fragments are still in `changelog.d/` and ride the
  replacement.
