# Windows Snapshot Lock + Cross-Remote JOIN Docs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every `agnes snapshot` path (create / drop / refresh / sweep and the `agnes query --auto-snapshot` fallback) work on Windows, and correct the analyst-facing docs that still describe a same-engine BigQuery multi-table JOIN as an open design question.

**Architecture:** `cli/snapshot_meta.py::snapshot_lock` is the only remaining POSIX-only (`fcntl.flock`) lock on the analyst-side CLI; it is replaced by `filelock.FileLock`, the same cross-platform primitive `cli/lib/push_lock.py` already uses (`fcntl` on POSIX, `msvcrt.locking` on Windows). The docs fix rewrites exactly two stale sentences — the "Cross-table JOIN with both remote" row in the `agnes-data-querying` skill and the matching bullet in `CLAUDE.md` — to state what `app/api/query.py::_bq_remote_execution_plan` actually does: every BigQuery `query_mode='remote'` table in one `--remote` statement is combined into ONE pushed-down `bigquery_query()` job. No server code changes.

**Tech Stack:** Python 3.12, `filelock>=3.13,<4` (already a core dependency in `pyproject.toml`), pytest.

**Spec:** No in-repo spec. The bug report is a support-chat message from an analyst on Windows (2026-09-03): `agnes snapshot create` and `agnes query --auto-snapshot` abort with `snapshot_lock requires POSIX fcntl — Windows is not supported`, and the skill told them a three-table BigQuery JOIN in one `--remote` statement "needs design (see #101)" although it runs fine (they verified the result matched a known number). Issue #101 was closed 2026-04-28. The code analysis behind this plan is reproduced in the *Findings* section below so the plan is self-contained.

## Global Constraints

- **Vendor-agnostic public repo.** No customer names, internal tracker keys, chat links, hostnames or project IDs in code, tests, comments, CHANGELOG, commit messages or the PR. GitHub issue/PR numbers (`#101`, `#160`) are fine.
- **No new dependency.** `filelock>=3.13,<4` is already in `[project].dependencies` (`pyproject.toml:66`). Do not add, bump or pin anything.
- **No new app-state surface.** Nothing here touches `src/repositories/`, `src/db.py` or `migrations/` — the A3 PG-first ratchet is not in play.
- **CHANGELOG discipline.** One bullet under `## [Unreleased]` → `### Fixed`, in the same PR. Never touch a released `## [X.Y.Z]` block.
- **No AI attribution** in commits or the PR.
- **Design specs are historical records.** `docs/archive/superpowers/specs/2026-04-27-claude-fetch-primitives-design.md` repeats the stale JOIN wording; leave it untouched.
- **Keep the PR small.** Out of scope: `delete_snapshot`'s `unlink` failing on Windows while another process holds the parquet open. Do not fix it here.
- **Windows test runs.** The full suite and the `fast` lane cannot run natively on Windows (`fcntl` elsewhere in `tests/`); run the named test files directly with the repo's venv (`.venv/Scripts/python.exe -m pytest …`). The fast/full lanes are CI's job on the push.

---

## Findings (verified against `main` @ 0.98.0 on 2026-09-04)

1. **Windows snapshot lock — confirmed defect.**
   - `cli/snapshot_meta.py:15-18` lazily imports `fcntl` (`_fcntl = None` on ImportError); `snapshot_lock()` (`cli/snapshot_meta.py:170-190`) raises `RuntimeError("snapshot_lock requires POSIX fcntl — Windows is not supported. …")` when `_fcntl is None`, else `fcntl.flock(fd, LOCK_EX)` on `snap_dir / ".lock"`.
   - Callers: `cli/commands/snapshot.py:108, 174, 277, 588` (create, drop, refresh, sweep) and `cli/commands/query.py:340-342` (`_create_auto_snapshot` → `_create_snapshot`). So all of `agnes snapshot` and `--auto-snapshot` are unusable on Windows.
   - `cli/lib/push_lock.py` already wraps `filelock.FileLock` for the push/update locks — the pattern to mirror.
   - The rest of the install path is cross-platform (`pq.write_table`, `CREATE OR REPLACE VIEW`, no symlinks / `os.rename`). The lock is the only Windows blocker.
   - Baseline on native Windows (venv at repo root): `tests/test_snapshot_meta.py` → 1 failed / 4 passed (`TestSnapshotLock::test_lock_is_exclusive`); `tests/test_cli_snapshot.py tests/test_cli_snapshot_create.py tests/test_cli_snapshot_from_query.py tests/test_cli_query_auto_snapshot.py tests/test_snapshot_ttl.py tests/test_rolling_snapshot.py tests/test_snapshot_shape_warnings.py` → 18 failed / 69 passed, every failure carrying the `Windows is not supported` RuntimeError.

2. **Stale cross-remote JOIN wording — confirmed docs defect.**
   - `app/api/query.py:3791-3795` (`_bq_remote_execution_plan` docstring): *"Multiple BQ tables, same project: combined into ONE wrap (single jobs.query)"*. Multi-table BigQuery JOIN in one `--remote` statement is supported by design.
   - Snapshotting one side stays necessary only for (a) cross-engine statements — `src/remote_engines.py` refuses them with `remote_cross_engine_unsupported`, and (b) a remote table mixed with a local/Keboola/Jira master view — Skip rule 3 of the plan falls through to the slow ATTACH path.
   - Stale text lives in exactly two places: `cli/skills/agnes-data-querying.md:106` and `CLAUDE.md:390-392`. No test asserts on either sentence (`git grep -n "#101" tests/` → nothing).

3. **Distribution.** Only this repository is affected. The lock fix + skill ship in the CLI wheel (reaches analysts via `agnes update` after the next release); `CLAUDE.md` ships with the server image (read by Claude Code sessions over the repo and by the chat sandbox via `app/chat/agent_profile.py`). The reporter needs a new CLI release only, not a server deploy.

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `cli/snapshot_meta.py` | Modify `:11-18` (drop lazy `fcntl` import) and `:170-190` (`snapshot_lock`) | Sidecar metadata + the snapshot install lock; becomes `filelock`-based |
| `tests/test_snapshot_meta.py` | Extend `TestSnapshotLock` | Proves the lock serializes AND has no `fcntl` dependency |
| `cli/skills/agnes-data-querying.md` | Modify `:106` | Analyst-facing skill (served by `agnes skills show`) |
| `CLAUDE.md` | Modify `:390-392` | Agent rails read by Claude Code / chat sandbox |
| `CHANGELOG.md` | Add one `### Fixed` bullet under `## [Unreleased]` | Release notes |

No new files. No changes under `app/`, `src/`, `connectors/`.

---

### Task 1: Cross-platform `snapshot_lock` via `filelock.FileLock`

**Files:**
- Modify: `cli/snapshot_meta.py:1-18` (imports) and `cli/snapshot_meta.py:170-190` (`snapshot_lock`)
- Test: `tests/test_snapshot_meta.py` (class `TestSnapshotLock`)

**Interfaces:**
- Consumes: `filelock.FileLock` (`from filelock import FileLock`), already used the same way in `cli/lib/push_lock.py`.
- Produces: unchanged public signature `snapshot_lock(snap_dir: Path)` — a `contextlib.contextmanager` that blocks until it holds an exclusive lock on `snap_dir / ".lock"` and releases on exit. Every caller in `cli/commands/snapshot.py` and `cli/commands/query.py` keeps working untouched.

- [ ] **Step 1: Add the failing tests — the lock must work when the `fcntl` module is unavailable, and it must be an OS-level (cross-process) lock**

Append to `tests/test_snapshot_meta.py`, inside `class TestSnapshotLock` (after `test_lock_is_exclusive`):

```python
    def test_lock_works_without_fcntl_module(self, snap_dir, monkeypatch):
        """The lock must not depend on POSIX ``fcntl`` (Windows has none).

        ``sys.modules["fcntl"] = None`` makes any ``import fcntl`` raise
        ImportError; reloading the module under that condition simulates a
        Windows interpreter on every platform. After the reload the lock
        must still be acquirable and release cleanly.
        """
        import importlib
        import sys

        import cli.snapshot_meta as snapshot_meta

        monkeypatch.setitem(sys.modules, "fcntl", None)
        importlib.reload(snapshot_meta)
        try:
            with snapshot_meta.snapshot_lock(snap_dir):
                assert (snap_dir / ".lock").exists()
        finally:
            monkeypatch.undo()
            importlib.reload(snapshot_meta)

    def test_lock_is_exclusive_across_processes(self, snap_dir):
        """A second *process* blocks until the first releases (OS-level lock).

        The thread test above proves nothing on a lock that is only
        thread-local; snapshot installs run in separate ``agnes`` processes.
        """
        import subprocess
        import sys
        import time

        child = (
            "import sys, time; from pathlib import Path; "
            "from cli.snapshot_meta import snapshot_lock; "
            "d = Path(sys.argv[1]); "
            "t0 = time.monotonic(); "
            "lock = snapshot_lock(d); lock.__enter__(); "
            "print(f'{time.monotonic() - t0:.3f}'); "
            "lock.__exit__(None, None, None)"
        )
        with snapshot_lock(snap_dir):
            proc = subprocess.Popen(
                [sys.executable, "-c", child, str(snap_dir)],
                stdout=subprocess.PIPE, text=True,
            )
            time.sleep(0.5)  # child must still be waiting on the lock here
            assert proc.poll() is None, "child acquired the lock while parent held it"
        out, _ = proc.communicate(timeout=10)
        assert proc.returncode == 0, out
        assert float(out.strip()) >= 0.4, f"child did not wait for the parent: {out!r}"
```

Keep the existing thread-based `test_lock_is_exclusive` as is — it becomes runnable on Windows after the fix. If the child process cannot import `cli` (cwd is not the repo root under `-n auto`), pass `cwd=str(Path(__file__).resolve().parents[1])` to `Popen`.

- [ ] **Step 2: Run the tests to verify they fail**

On Linux/macOS:

```bash
.venv/bin/pytest tests/test_snapshot_meta.py -v --tb=short
```

On Windows (from the worktree, venv at the main checkout):

```powershell
..\..\.venv\Scripts\python.exe -m pytest tests\test_snapshot_meta.py -v --tb=short -p no:cacheprovider
```

Expected: `test_lock_works_without_fcntl_module` FAILS with `RuntimeError: snapshot_lock requires POSIX fcntl — Windows is not supported` on every platform. On Windows `test_lock_is_exclusive` and `test_lock_is_exclusive_across_processes` fail the same way; on POSIX those two pass already (`fcntl.flock` is a real OS lock).

- [ ] **Step 3: Replace the `fcntl` lock with `filelock.FileLock`**

In `cli/snapshot_meta.py`, delete lines 11-18 (the comment block + lazy import):

```python
# `fcntl` is POSIX-only. The CLI is primarily targeted at Mac/Linux laptops, but
# import-time failure on Windows would make the whole module (incl. read_meta /
# list_snapshots) unusable. Make the import lazy so non-locking helpers still
# work; `snapshot_lock` raises a clear error if anything tries to acquire it.
try:
    import fcntl as _fcntl  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover — exercised only on Windows
    _fcntl = None  # type: ignore[assignment]
```

and add a plain third-party import after `from typing import Optional`:

```python
from filelock import FileLock
```

Then replace the whole `snapshot_lock` function (lines 170-190) with:

```python
@contextlib.contextmanager
def snapshot_lock(snap_dir: Path):
    """Exclusive lock on ``snap_dir/.lock`` — serializes snapshot installs.

    Concurrent ``agnes snapshot create`` invocations (and the
    ``agnes query --auto-snapshot`` fallback) queue here. Backed by
    :class:`filelock.FileLock` — ``fcntl.flock`` on POSIX, ``msvcrt.locking``
    on Windows — the same cross-platform primitive ``cli/lib/push_lock.py``
    uses, so the CLI has no POSIX-only lock left. Blocking, no timeout: the
    OS releases the lock when the holder exits, crashes included, so there
    is no stale-lock handling to do.
    """
    snap_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(str(snap_dir / ".lock")):
        yield
```

Notes for the implementer:
- `FileLock(...)` with the default `timeout=-1` blocks forever, which preserves the current queueing behaviour (the old `LOCK_EX` also blocked).
- Do NOT pre-`touch()` the lock file — `filelock` creates it. On Windows `filelock` also removes the file on release; `.lock` has never been listed by `list_snapshots` (it globs `*.parquet`), so nothing observes its presence between locks.
- Do not add a `timeout=` or a `Timeout` except branch: `snapshot_lock` semantics are "wait", unlike `push_lock.acquire_or_skip` which is "skip". Do not import from `cli.lib.push_lock` either — that helper's non-blocking contract is the opposite of what the snapshot paths need.
- Verify nothing else references the old symbol: `git grep -n "_fcntl\|fcntl" cli/` must print nothing after the edit.

- [ ] **Step 4: Run the tests to verify they pass**

```bash
.venv/bin/pytest tests/test_snapshot_meta.py -v --tb=short
```

Expected: all 3 `TestSnapshotLock` tests PASS plus the 4 pre-existing metadata tests, on POSIX and on Windows. On Windows additionally run the seven snapshot CLI test files from *Findings §1*:

```powershell
..\..\.venv\Scripts\python.exe -m pytest tests\test_cli_snapshot.py tests\test_cli_snapshot_create.py tests\test_cli_snapshot_from_query.py tests\test_cli_query_auto_snapshot.py tests\test_snapshot_ttl.py tests\test_rolling_snapshot.py tests\test_snapshot_shape_warnings.py -q --tb=short -p no:cacheprovider
```

Expected: `87 passed` (was `18 failed, 69 passed`). If any of the 18 still fails, the failure must NOT mention `fcntl` — anything else is a separate Windows path-handling bug; report it in the PR body, do not widen the PR.

- [ ] **Step 5: Run the post-edit quality gate and the impacted lane**

The PostToolUse hook already ran ruff + mypy on the edited file; confirm by hand on POSIX:

```bash
.venv/bin/ruff check cli/snapshot_meta.py tests/test_snapshot_meta.py
.venv/bin/mypy cli/snapshot_meta.py
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

Expected: ruff clean, mypy clean (the `type: ignore` comments went away with the import), impacted lane green.

- [ ] **Step 6: Commit**

```bash
git add cli/snapshot_meta.py tests/test_snapshot_meta.py
git commit -m "fix(cli): make the snapshot lock cross-platform via filelock

snapshot_lock used fcntl.flock and refused to run on Windows, which took
out every agnes snapshot subcommand and the --auto-snapshot fallback.
Replace it with filelock.FileLock, the primitive the push/update locks
already use; blocking semantics are unchanged."
```

---

### Task 2: Correct the cross-remote JOIN guidance (skill + CLAUDE.md)

**Files:**
- Modify: `cli/skills/agnes-data-querying.md:106` (last row of the *When NOT to use `agnes snapshot create`* table)
- Modify: `CLAUDE.md:390-392` (last bullet of *When NOT to use `agnes snapshot create`*)

**Interfaces:**
- Consumes: the behaviour documented in `app/api/query.py::_bq_remote_execution_plan` (Findings §2) and the error names `remote_scan_too_large` (`app/api/query.py`) and `remote_cross_engine_unsupported` (`src/remote_engines.py`). Both names exist on `main`; do not invent new ones.
- Produces: nothing programmatic. Both texts must agree with each other and with the code.

- [ ] **Step 1: Prove the stale wording is present (the docs equivalent of a failing test)**

```bash
git grep -n "see #101\|needs design\|requires more thought" -- CLAUDE.md cli/skills/agnes-data-querying.md
```

Expected: exactly two hits — `cli/skills/agnes-data-querying.md:106` and `CLAUDE.md:392`.

- [ ] **Step 2: Rewrite the skill row**

In `cli/skills/agnes-data-querying.md`, replace line 106:

```markdown
| Cross-table JOIN with both remote | Use `agnes snapshot create` for one side + `agnes query --remote` for the other; full cross-remote JOIN needs design (see #101) |
```

with:

```markdown
| Multi-table JOIN, every table BigQuery `remote` | Run it as ONE `agnes query --remote` statement — all BigQuery remote tables in the statement are pushed down together as a single BQ job, still subject to the `remote_scan_too_large` scan cap (narrow the `WHERE` or pivot to `agnes snapshot create` if the cap is hit). Snapshot one side first ONLY when the JOIN crosses engines (BigQuery + Databricks → 400 `remote_cross_engine_unsupported`) or mixes a remote table with a `local` one (that combination silently falls back to the slow ATTACH path). |
```

- [ ] **Step 3: Rewrite the CLAUDE.md bullet**

In `CLAUDE.md`, replace lines 390-392:

```markdown
- Cross-table JOIN with both tables remote: combine `agnes snapshot create` for one
  side + `agnes query --remote` for the other; full cross-remote JOIN
  requires more thought (see #101 for design space).
```

with:

```markdown
- Multi-table JOIN where every table is BigQuery `remote`: run it as ONE
  `agnes query --remote` statement. All BigQuery remote tables in the
  statement are pushed down together as a single BQ job
  (`_bq_remote_execution_plan` wraps them in one `bigquery_query()`), still
  subject to the `remote_scan_too_large` cap — narrow the `WHERE` or pivot to
  `agnes snapshot create` if the cap is hit. Snapshot one side first ONLY
  when the JOIN crosses engines (BigQuery + Databricks →
  `remote_cross_engine_unsupported`) or mixes a remote table with a `local`
  one, which falls back to the slow ATTACH path instead of pushing down.
```

The *Hybrid Queries (BigQuery + Local)* section that follows already covers the remote + local case and needs no change.

- [ ] **Step 4: Verify the stale wording is gone and the new wording names real things**

```bash
git grep -n "see #101\|needs design\|requires more thought" -- CLAUDE.md cli/skills/agnes-data-querying.md
git grep -n "remote_cross_engine_unsupported" -- src/remote_engines.py
git grep -n "\"remote_scan_too_large\"" -- app/api/query.py
git grep -n "def _bq_remote_execution_plan" -- app/api/query.py
```

Expected: the first command prints nothing; the other three each print at least one line (the names the docs now cite exist in code).

Then confirm the packaged skill is the file you edited (it is read from the wheel):

```bash
.venv/bin/agnes skills show agnes-data-querying | grep -n "Multi-table JOIN"
```

Expected: one line.

- [ ] **Step 5: Commit**

```bash
git add cli/skills/agnes-data-querying.md CLAUDE.md
git commit -m "docs: same-engine BigQuery multi-table JOINs run as one pushed-down job

The data-querying skill and CLAUDE.md still sent analysts to snapshot one
side of a two-remote-table JOIN and pointed at #101 as an open design
question. #101 closed in April; _bq_remote_execution_plan combines every
BigQuery remote table of a statement into a single bigquery_query() call.
Keep the snapshot advice only for cross-engine and remote+local mixes."
```

---

### Task 3: CHANGELOG bullet, verification loop, PR

**Files:**
- Modify: `CHANGELOG.md` — `## [Unreleased]` → `### Fixed` (add ONE bullet at the top of that list, before the existing "A chat upload whose filename has a space…" bullet)

**Interfaces:**
- Consumes: Tasks 1 and 2 committed on this branch.
- Produces: a branch ready for `/agnes-review` and a PR.

- [ ] **Step 1: Add the CHANGELOG bullet**

Insert under `### Fixed` in `## [Unreleased]`, as the first bullet:

```markdown
- **`agnes snapshot` and `agnes query --auto-snapshot` now run on Windows.** Every snapshot subcommand (create, drop, refresh, expiry sweep) and the auto-snapshot fallback took the install lock through `fcntl.flock`, which does not exist on Windows, so all of them aborted with "snapshot_lock requires POSIX fcntl — Windows is not supported" before touching any data. The lock is now `filelock.FileLock` — the same cross-platform primitive the push and update locks already use (`fcntl` on POSIX, `msvcrt.locking` on Windows) — with the same blocking, queue-behind-the-holder semantics. The rest of the snapshot install path was already portable, so this is a client-side fix that reaches analysts with the next CLI release; no server change is involved. In the same change the `agnes-data-querying` skill and `CLAUDE.md` stop describing a multi-table JOIN over BigQuery `remote` tables as an open design question (#101 closed in April): every BigQuery remote table in one `agnes query --remote` statement is pushed down together as a single job, subject to the `remote_scan_too_large` cap, and snapshotting one side first is only needed when the JOIN crosses engines or mixes a remote table with a local one.
```

- [ ] **Step 2: Vendor-agnostic and attribution scan**

```bash
git grep -n -i "FAI-[0-9]\|chat.google\|groupon\|foundry" -- $(git diff --name-only origin/main...HEAD)
git log origin/main..HEAD --format='%B' | grep -n -i "FAI-[0-9]\|claude\|co-authored\|generated with" || echo "commits clean"
```

Expected: the first command prints nothing; the second prints `commits clean`. Anything else: fix the file / `git commit --amend` before continuing.

- [ ] **Step 3: Run the verification loop (`verify-agnes-change`, cheapest first)**

```bash
.venv/bin/python scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

Expected: sync-map clean (the diff touches no sync-map row — no repo, no endpoint, no migration), changelog integrity green (released blocks untouched), impacted and fast lanes green. On native Windows the two lanes cannot run; run instead the eight snapshot test files listed in Task 1 Step 4 plus `tests/test_changelog_integrity.py`, and let CI run the lanes on the push.

- [ ] **Step 4: Commit**

```bash
git add CHANGELOG.md docs/superpowers/plans/2026-09-04-windows-snapshot-lock-and-cross-remote-join-docs.md
git commit -m "changelog: Windows snapshot lock + cross-remote JOIN wording"
```

- [ ] **Step 5: Review, push, PR**

Run `/agnes-review` on the branch (the rules reviewer fires; architecture / rbac / parity are out of scope for this diff). Address BLOCKING findings, then push. Uppercase-prefixed branch names collide with existing lowercase `ma/*` refs on a case-insensitive filesystem, so push by explicit refspec:

```bash
git push origin "HEAD:refs/heads/$(git branch --show-current)"
```

Then open the PR with `gh pr create --base main` and this body:

```markdown
## Summary
- `cli/snapshot_meta.py::snapshot_lock` used `fcntl.flock`, so every `agnes snapshot` subcommand and the `agnes query --auto-snapshot` fallback aborted on Windows. It now uses `filelock.FileLock` (the primitive `cli/lib/push_lock.py` already uses); blocking semantics unchanged, no new dependency.
- `cli/skills/agnes-data-querying.md` and `CLAUDE.md` no longer describe a same-engine BigQuery multi-table JOIN as an open design question (#101 is closed) — `_bq_remote_execution_plan` pushes every BigQuery remote table of a `--remote` statement down as one job. Snapshot-one-side advice is kept only for cross-engine and remote+local mixes.

## Tests
- `tests/test_snapshot_meta.py::TestSnapshotLock` — thread exclusivity (existing), cross-process exclusivity (new), lock works with the `fcntl` module unavailable (new).
- On native Windows the eight snapshot test files go from 19 failures to 0.

## Out of scope
- `delete_snapshot` unlinking a parquet another process holds open fails on Windows (`PermissionError`). Separate edge case; not touched here.
```

Title: `fix(cli): cross-platform snapshot lock; correct cross-remote JOIN docs`.

Expected: PR open against `main`; CI (`fast` + full lanes) green; `/agnes-review` reports no BLOCKING findings.

---

## Self-review

- **Coverage:** Finding 1 (lock) → Task 1; Finding 2 (docs, both spots) → Task 2; CHANGELOG + vendor scan + verification + PR → Task 3. The acceptance criteria — snapshot create / auto-snapshot succeed on Windows; skill + CLAUDE.md no longer cite #101 and describe JOIN support correctly — map to Task 1 Step 4 and Task 2 Step 4 respectively.
- **Placeholders:** none; every edit shows the exact before/after text or code.
- **Consistency:** `snapshot_lock(snap_dir: Path)` keeps its signature across Task 1 and its callers; the two doc rewrites cite the same three identifiers (`_bq_remote_execution_plan`, `remote_scan_too_large`, `remote_cross_engine_unsupported`) and Task 2 Step 4 proves each exists.
