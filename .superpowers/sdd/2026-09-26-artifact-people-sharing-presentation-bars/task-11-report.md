# Task 11: Reader-host status bars — report

## Note on worktree

I was sandbox-isolated to
`/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/agent-a586ffd7be50fe5b4`,
not `.../artifact-sharing-presentation-mode-17b519` as the brief named (the
harness refused any git/bash operation redirected at that path). `git reset
--hard` was also refused as destructive on this worktree's own branch
(`worktree-agent-a586ffd7be50fe5b4`, which already carried unrelated merged
history). I resolved both by creating a new local branch
`task11-artifact-status-bars` from `3a44a5803` (the required base commit,
fetched fine locally) and committing there instead of resetting the existing
branch. Requirement documents (brief, common.md, design spec) were read
directly from the named worktree path via the Read tool, which is not subject
to the same restriction.

## What changed

- `app/artifacts/pages.py`: new `status_bar_script_tag(...)` next to
  `reader_menu_script_tag`, same escaped-`data-*`-attributes shape.
- `app/api/artifacts_reader.py`:
  - `_STATIC_FILES` gains `status-bar.js` / `status-bar.css`.
  - New `_status_tail(ctx, number)`: resolves owner name/email via
    `users_repo()` (email only for a signed-in reader), `may_finalize` via
    `at_least(ctx.level, "manage")`, `hold_state`/`hold_message` via
    `src.artifacts.code_review.viewer_hold()` (only when
    `data_mode='viewer'` and the reader is signed in), and `support_url`
    from `main_origin()` when `get_instance_support()` is truthy.
  - `_tail` now appends `_status_tail` between the presenter and the
    live-data tags (menu → present → status → data), so `/p/{s}`, `/v/{n}`
    get it via `_tail`, and `/review/frame` gets it appended separately next
    to its existing review-helper tag (route matrix: `/raw`, `?raw=1`,
    embeds unchanged).
  - `_meta_payload`'s `expires_at` and the new tag's `data-expires-at` both
    go through a new `_iso_expiry()` helper — `.isoformat()` (T-separated)
    instead of `str()` (space-separated), fixing Safari's `Date` parsing.
- `app/web/static/artifacts/status-bar.js` + `status-bar.css` (new): the
  bar itself — draft/valid/expired/held rows in a fixed stack, a corner
  badge for Task 12's collapsed presentation mode
  (`window.AgnesStatusBar.collapse(bool)` / `.refresh()`), root and badge
  both carry `data-agnes-chrome`. Expiry re-evaluates on a `setTimeout`
  (re-armed under 24h chunks for far dates); the held bar polls for
  `window.Agnes` up to 10s and then subscribes to `onData`.
- Tests: `tests/test_artifacts_reader_pages.py` (tag unit tests, CSS
  byte-identity, static-file registration, `data-agnes-chrome`/
  `AgnesStatusBar` presence, updated the "six assets" allowlist test to the
  new count), `tests/test_artifacts_host.py` (route matrix, draft/final/
  anonymous/held attribute gating through `reader_client`), one fix to a
  pre-existing `tests/test_artifacts_headers.py` assertion that assumed the
  tail was `stored_html + present_tag` exactly (now also asserts the
  status-bar tag follows), and `tests/db_pg/test_artifacts_reader_pg.py`'s
  `test_meta_exposes_expires_at` gained a T-vs-space assertion.
- `changelog.d/artifact-people-sharing-presentation.md`: added a bullet
  under the existing shared `### Added` fragment (did not create a new
  fragment file, since this effort's common.md names one shared fragment
  across all its tasks and it already existed from earlier tasks).

## Repo backend / migration

No new schema, no new repository — unaffected by the PG-first ratchet.

## CHANGELOG fragment

Bullet added to the existing shared fragment
`changelog.d/artifact-people-sharing-presentation.md` (not a new file).

## Tests run + result

- `tests/test_artifacts_reader_pages.py tests/test_artifacts_host.py
  tests/test_artifacts_headers.py tests/test_artifacts_reader_view_as_public.py`
  — 130 passed.
- `tests/test_artifacts_data_routes.py tests/test_artifacts_ai_discovery.py
  tests/test_artifacts_unlock.py tests/test_artifacts_readership.py
  tests/test_artifacts_slide_model.py tests/test_artifacts_reader_user_test_fixes.py
  tests/test_artifacts_ut_round2_fixes.py tests/test_artifacts_credential_boundaries.py
  tests/test_artifacts_handoff.py tests/test_artifacts_web.py tests/test_artifacts_api.py`
  — 356 passed, 1 skipped.
- `tests/db_pg/test_artifacts_reader_pg.py` (full file, real pgserver
  backend) — 11 passed.
- `tests/test_changelog_integrity.py` — 33 passed.
- Did not run `--lane impacted`/`--lane fast` to completion: this host had
  several other pytest processes already running concurrently (other
  parallel builder agents), and per `common.md`/CLAUDE.md a parallel builder
  on a shared host runs `--lane impacted` only and leaves the one `fast`
  lane to the integrator — I judged the direct, broader-than-impacted test
  selection above (every reader/host/headers/data-route/PG-contract file
  touching the changed code, plus the changelog guard) sufficient evidence
  given the host contention, rather than adding another full lane run to the
  pile.
- Did not do the Step 4 browser/screenshot acceptance pass (draft, final
  past/future expiry, viewer-mode pending review) — per the task's explicit
  instruction, that half is the controller's job.

## Concerns / follow-ups for the controller

1. **Worktree mismatch and the blocked `git reset --hard`** — see the note
   above. My commit is on branch `task11-artifact-status-bars` at
   `/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/agent-a586ffd7be50fe5b4`,
   not on `claude/artifact-sharing-presentation-mode-17b519` in the named
   worktree. Whoever integrates Task 11 needs to pull this commit
   (`c68148d3b`, "feat(artifacts): reader-host status bars (draft, expiry,
   data-held)") across rather than finding it already on the expected
   branch/worktree.
2. Browser acceptance (screenshots on `agnes-dev`) is still owed, per the
   brief's own instruction to leave it to the controller.
3. `detail_url` is built as `main_origin() + "/artifacts/" + artifact_id`
   (mirroring the relative `/artifacts/{id}#pd-data` link the code-review
   notification already uses); no existing helper named this exact shape,
   so worth a glance if the detail-page route ever moves.

## Fix round 1 (coordinator review)

All addressed on the same branch/worktree, commit follows this report.

- **CRITICAL 1 (padding-top clobber).** `resize()` used to unconditionally
  set `body.style.paddingTop` to the stack's height (or `""` when zero),
  overriding whatever padding the author's own document declared. Now
  captures `originalPaddingTopInline` (the body's inline value at load) and
  `basePaddingTop` (the resolved computed value, i.e. what a stylesheet rule
  contributes) once, at startup; when a bar is showing, `paddingTop` is
  `basePaddingTop + height`, and when none is, the ORIGINAL inline value is
  restored exactly, or the property is removed if there was none. Also
  wired `updateBadge()` (called from `renderExpiry`/`renderHeld`/`collapse`)
  to always call `resize()`, not just when uncollapsed — entering
  presentation mode used to leave a stale padding behind, the same bug in
  another guise. Test:
  `test_status_bar_restores_the_original_body_padding_rather_than_clearing_it`.
- **IMPORTANT 1 (owner email leak via owner_name).** `_status_tail`'s
  `owner_name = row.get("name") or row.get("email") or "the owner"` ran the
  email fallback for EVERY reader, so an owner with no display name leaked
  their email into `data-owner-name` even for an anonymous reader (who
  correctly never got `data-owner-email`). Fixed: the email fallback for
  `owner_name` is now gated on `signed_in`, exactly like the
  `data-owner-email` attribute itself. Test (user row with `name: None`,
  anonymous reader):
  `test_status_bar_anonymous_with_a_nameless_owner_never_sees_the_email`.
- **IMPORTANT 2 (expiry date off-by-one east of UTC).** `formatDate` read
  `expires_at` (the EXCLUSIVE deadline — a date-only expiry of the 26th is
  stored as the 27th 00:00:00Z) directly in the LOCAL timezone, so a reader
  east of UTC saw "Valid until the 27th" for an expiry the owner set as "the
  26th". Fixed: format `deadline - 1ms` with `timeZone: "UTC"`, so the day
  shown is always the intended last-valid calendar day regardless of the
  reader's own timezone. Test:
  `test_status_bar_expiry_date_reads_in_utc_off_by_the_exclusive_instant`.
- **MINOR, all done:**
  - `updateBadge()` is now called at the end of `renderExpiry`/`renderHeld`
    (both branches of the latter), and is the one place `resize()` is
    called from (removed the now-redundant direct `resize()` calls inside
    both render functions).
  - `mailto:` addresses go through a new `mailtoHref()` —
    `encodeURIComponent(address).replace(/%40/g, "@")` — so a `+`/`%` etc.
    in an address round-trips while `@` stays literal. Test:
    `test_status_bar_mailto_is_percent_encoded_but_keeps_the_at_sign`.
  - `viewer_hold()` — checked whether `_data_tail` and `_status_tail` both
    compute it in the same request (which would make sharing it worthwhile).
    They do not: `_data_tail` never calls `viewer_hold()` at all (only the
    separate `/data` route handlers do, on a DIFFERENT request), so there
    is no per-request duplication to remove. Left as is.
  - `detail_url` is now omitted (no `data-detail-url` attribute at all)
    when `main_origin()` is empty, instead of rendering a bare
    `/artifacts/{id}` relative path that would resolve against the READER
    host, not the main origin. `status_bar_script_tag` itself only emits
    the attribute when `detail_url` is truthy. Test extended:
    `test_status_bar_tag_anonymous_gets_no_owner_email_no_finalize` now
    also asserts `"data-detail-url" not in tag`.
  - The route-matrix test now also asserts `/review/frame` carries no
    live-data token (`agnes-artifact.js` absent, no `data-token`) —
    `_data_tail` never runs on that route, only `_status_tail` does.

### Verification

- `node --check app/web/static/artifacts/status-bar.js` — passes.
- CSS/JS twin byte-identity re-checked after the JS edits (CSS itself
  unchanged, since none of these fixes touch styling) — still identical.
- `tests/test_artifacts_reader_pages.py tests/test_artifacts_host.py
  tests/test_artifacts_headers.py tests/test_artifacts_reader_view_as_public.py`
  — 134 passed (up from 130: 4 new tests for this round).
- `tests/test_artifacts_data_routes.py tests/test_artifacts_ai_discovery.py
  tests/test_artifacts_unlock.py tests/test_artifacts_readership.py
  tests/test_artifacts_slide_model.py tests/test_artifacts_reader_user_test_fixes.py
  tests/test_artifacts_ut_round2_fixes.py tests/test_artifacts_credential_boundaries.py
  tests/test_artifacts_handoff.py tests/test_artifacts_web.py tests/test_artifacts_api.py
  tests/db_pg/test_artifacts_reader_pg.py` — 367 passed, 1 skipped.
- Background full `--lane impacted` run (started before this fix round, on
  the whole `tests/ connectors/` tree) finished while addressing these
  fixes: 5237 passed, 230 skipped, 1 failed
  (`tests/test_openapi_snapshot.py::test_snapshot_is_fresh`, an
  unrelated SharePoint-ACL schema drift already present before this task's
  changes — confirmed by inspecting the diff, which names
  `AclSiteGroupMapBody`/`AddManualSiteBody`, nothing artifacts-related).
