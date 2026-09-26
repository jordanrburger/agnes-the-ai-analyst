### Task 8: Web — People & access panel — report

**Environment note.** The environment's isolated worktree for this session
was `.claude/worktrees/agent-a72e4dc7bc52776d3` (not the
`artifact-sharing-presentation-mode-17b519` path named in the task brief's
`common.md` — the sandbox refused git/source operations redirected to that
other worktree). The brief and common.md were read from that other worktree
via the Read tool (read-only), and all git/test work was done in
`agent-a72e4dc7bc52776d3` after `git reset --hard 3a44a5803` confirmed the
same base commit ("Merge Task 10: expiry for final artifacts"). Branch name
in this worktree is `worktree-agent-a72e4dc7bc52776d3`, not
`claude/artifact-sharing-presentation-mode-17b519`; the commit is otherwise
scoped exactly to Task 8.

**What changed:**
- `app/web/router.py` — `svc.repo.user_grants_for(pub["id"])` fetched
  alongside `shared_with`, exposed to the template as `shared_users`
  (try/except-guarded, matching the existing group-levels lookup style).
- `app/web/templates/artifact_detail.html` — new "People with access" block
  inside the People & access panel, gated by `_edit_groups` (owner/admin
  only, per the brief — unlike the group table this is NOT read-only-visible
  to a plain reader, since naming individuals is one step further than
  naming a group). Server-rendered rows carry name/email as escaped `data-*`
  attributes (`pages.py` convention); ids `pd-people-list` (tbody),
  `pd-people-add-input`, `pd-people-add`, `pd-people-add-options`,
  `pd-people-empty`. Reuses `.data-table.pd-access__groups`, `.fbar-select`,
  `.pd-actions-cell`, `.pd-sub`, `--ds-*` tokens — no new CSS.
- `app/web/static/js/artifacts.js` (inside the existing `accessPanel()`
  IIFE, same file `artifacts.js` per the brief's line range):
  - hydrates server-rendered people rows' `data-name`/`data-email` into
    `textContent` (never `innerHTML`);
  - "Add person" input: 250 ms debounce, queries `GET /api/artifacts/people`
    only at ≥2 characters, populates a `<datalist>` with `name <email>`
    labels;
  - picking a person adds a row (role select, default Reader) + Remove,
    exactly like the group picker's `newRow`/`wireRow` pair;
  - Save access now issues an independent `PUT /api/sharing/artifact/{id}`
    with `{users: [...]}` (no `group_ids`) when people changed, alongside
    the existing group PUT which sends `{group_ids, levels}` (no `users`);
  - `refusal()` extended: a `409 audience_exceeded` now appends the named
    people from `uncovered_people` (`{user_id, name}`) inline in the error
    text, per the brief.
- `tests/test_artifacts_api.py` — `FakeArtifactsRepo` gained
  `user_grants_for` + a test-only `set_user_grant` seeding helper (no
  `users` table to join in the fake, so it stores the denormalized row
  directly), mirroring the existing `grants_for`/`set_grant` pair.
- `tests/test_artifacts_web.py` — new
  `test_detail_page_has_people_section`: for the owner, both
  `pd-people-add-input` and `pd-people-list` are present and a seeded
  direct grant's name/email render; for a plain reader, both ids are
  absent.

**Repo backend:** no schema/repo change (Task 8 is UI only; the PG-only
`artifact_user_grants` table and `ArtifactsPgRepository.user_grants_for`
already existed from Task 4).

**Migration:** none in this task.

**CHANGELOG fragment:** not added — this task is one piece of a larger
in-progress feature (people sharing / presentation mode); per repo
convention a single fragment covers the whole user-visible feature, added
by whichever task lands last. No existing `changelog.d/artifact-people-
sharing-presentation.md` fragment was present to append to at this base
commit; leaving this to the task that closes out the effort avoids
fragment-content churn across parallel tasks.

**Tests run:**
- `pytest tests/test_artifacts_web.py -q` — 101 passed (new test included).
- `pytest tests/test_artifacts_api.py tests/test_design_system_contract.py -q`
  — 217 passed (confirms the `FakeArtifactsRepo` addition didn't regress
  anything and no design-system rule was violated).
- `node --check app/web/static/js/artifacts.js` — syntax OK.
- Browser verification (brief Step 4's `preview_start` + screenshot) was
  explicitly left to the controller per the task instructions.

**Concerns / follow-ups for the controller:**
1. Manual browser check (second half of brief Step 4) not done here by
   design — please verify the type-ahead's live `/api/artifacts/people`
   query and the Save-access flow end-to-end against a running instance.
2. The people-list visibility rule (owner-only, not read-only-visible like
   groups) was inferred from the brief's literal test requirement ("absent
   for a Reader") rather than stated explicitly in spec §1; flag if the
   design intended a read-only view for non-owners too.
3. CHANGELOG fragment intentionally deferred — confirm which task is
   expected to add it, or say if each task should add its own bullet under
   one shared fragment file instead.

---

### Fix round 1 (coordinator review)

- **Out-of-order type-ahead race** — the debounce timer only stopped a
  query that had not left yet; a slow earlier response could still resolve
  after a later one and overwrite its results. Fixed by tagging each fetch
  with the query it answers and dropping the response (before AND after
  parsing the body) unless `peopleAddInput.value.trim()` still equals that
  query at resolution time.
- **`422 unknown_user`** — `refusal()` now renders "No Agnes account for
  `<email>`." (via `textContent`, same as every other `refusal()` string)
  instead of falling through to the generic "Request failed (HTTP 422)".
- **`429 rate_limited` on the search itself** — the debounced fetch now
  checks `r.status === 429` and shows "Too many searches, try again in a
  minute." via `showErr(errEl, …)` instead of silently resolving to an
  empty result list.
- Controller ruling applied: the people list stays owner/admin-only, no
  read-only view added for other viewers — no template change needed.

Tests re-run: `pytest tests/test_artifacts_web.py -q` → 101 passed;
`node --check app/web/static/js/artifacts.js` → OK.
