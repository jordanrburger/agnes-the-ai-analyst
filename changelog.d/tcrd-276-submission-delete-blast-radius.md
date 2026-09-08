### Fixed
- **A rejected upload can no longer take down an item people depend on.** One
  rule now governs both destructive paths — an upload may only remove the item
  when removing it takes nothing away from anybody: never published, nothing
  installed, no versions beyond that submission. It is stated once in
  `src/store_versions.py` and enforced in the two places that had each answered
  it their own way. Note the bound is *not* "is this the item's only version": a
  published skill that only ever had one version is still somebody's skill.
- **The admin review queue cannot remove a published or installed item.** On
  `/admin/store/submissions/<id>` the button read `Delete` under a confirm
  reading *"Delete submission and its bundle?"*, while the handler dropped the
  whole entity, `rmtree`d its directory and removed every user's install — so
  triaging one rejected version could take a published skill away from everyone
  who had installed it. The route now refuses with 409 `item_has_dependents`
  and the page links out to the item's own page, where the hard-delete confirm
  already lives, and says which of the three reasons applies. For an upload
  nobody depends on the label says what it does — **Delete item + all
  installs** — and the confirm states the reach. A submission with no linked
  entity (TTL-purged or legacy) gets **Delete submission record**, because
  there the reach really is one row.
- **The nightly blocked-bundle sweep no longer deletes live items.**
  `purge_blocked_bundles` reclaimed bytes by `rmtree`-ing the entity directory
  and dropping the entity row for *every* candidate, so a rejected version on a
  published skill removed the skill, its live bundle and all of its installs
  once `guardrails.blocked_bundle_ttl_days` elapsed — automatically, with no
  admin action. Its "excludes approved (live entity, never purge)" guard reads
  the *submission's* status, not whether the item is live, so it never covered
  this. The sweep now reclaims only the rejected version's
  `versions/v<N>/plugin/` bytes and leaves the item, its live bundle and its
  installs alone; an upload nobody depends on is still purged whole, so
  quarantined spam does not accumulate. The result dict gained `items_spared`.
- **TTL expiry no longer lifts a quarantine.** `mark_bundle_purged` always
  nulled the submission's `entity_id`, which was right when the entity went
  with the bundle but not when the item survives: `_entity_review_blocked`
  finds rejected rows *by* `entity_id`, so a spared hidden item would have
  become servable again once its rejected version's bytes were reclaimed, and
  the admin detail page would have lost its version switcher and entity
  timeline. The method takes `keep_entity_link` on both backends, and the sweep
  passes it whenever the item survived.
- **A hard delete no longer orphans votes, lint findings or sibling submission
  rows.** The submission route had an open-coded partial copy of the entity
  hard-delete's cleanup: it skipped `mark_deleted_for_entity`,
  `store_entity_votes_repo().delete_all_for_entity` and
  `store_lint_repo().delete_for_entity`, leaving sibling submissions pointing at
  a deleted `entity_id` and votes plus findings unreachable. Both routes now go
  through one `_purge_entity` path in `app/api/store.py`. Submission rows are
  tombstoned (`status='deleted'`) instead of destroyed — the sha256, size and
  verdict survive under the queue's **Deleted** filter, matching the entity
  hard-delete — and the `audit_log` params record how many installs, versions
  and votes went with it.
- **The nightly sweep now reports what it spared.** `store-blocked-purge` runs
  unattended at 04:00, and sparing a live item is the whole point of the change
  above — but its audit row carried only `ttl_days` / `purged` / `skipped`, so
  the one destructive job nobody watches said nothing about the case it was
  fixed for and an admin had to read server logs to confirm the fix was
  working. `items_spared` was already returned (`purge_blocked_bundles`' own
  docstring says it exists "so the admin endpoint can emit a sensible audit
  row"); the row now carries it, and it is readable on `/admin/activity` under
  `job:store-blocked-purge`.
- **The reason Delete is absent now names every condition that applies, not
  just the first.** A submission whose item is published *and* installed read
  as only "it is published", leaving the people out of a sentence whose whole
  job is naming who is affected — while the install count sat on the page
  already. It reads "12 people have it installed, it is published and it has
  other versions", ordered by what an admin acts on: people, then the public
  commitment, then history. A lone reason keeps its self-explaining long form
  ("it is published, so anyone can install it"); in a list the clauses stay
  short, because that trailing explanation's own comma turns a joined
  sentence into a run-on. A condition is claimed only when it is actually
  known, so the version clause is not asserted off an install count.
- **The review queue can be triaged without opening every row.** Three gaps,
  all on `/admin/store/submissions`. An **Item** column now says what the item
  itself is doing — a row the author deliberately made Private sat in the
  Pending chip pulsing "awaiting review" and would never be published, while
  `list_for_admin`'s LEFT JOIN had been selecting the item's live
  `visibility_status` all along and no column drew it. It reads **Published**
  / **Quarantined** / **Private draft** / **Archived** / **In review**, with
  the raw enum kept in the cell's `title`. `hidden` is deliberately NOT
  labelled off `visibility_status` alone: it is written both by the author
  choosing Private and by guardrail quarantine, so on the review queue — of
  all pages — a visibility-only read would have rendered a quarantined item
  as "Private", misreporting the state the page exists to act on. It splits on
  `entity_has_adverse_verdict`, the same exported predicate the detail page
  uses, one call per distinct item. A row whose item is gone reads **Deleted**:
  a hard delete tombstones the submission and deliberately keeps its
  `entity_id`, so the join yields a null visibility that is not the same as
  "this row never had an item" — every row on the queue's own Deleted filter
  would otherwise have read "Unknown". (`_SKILL_VISIBILITY` is not reused here:
  it answers a member's "who can see this?", where "Everyone" is the audience
  and the right word; a reviewer is asking "did we block this, or did the
  author just not publish it?") The **When** column leads with a
  relative age ("29m ago") instead of absolute UTC only, so nobody computes a
  stuck submission's age by hand — same `data-rel-since` hook and wording the
  detail page already used. And the **auto-refresh is bounded**: it reloaded
  the whole list every five seconds for as long as any row was pending, all
  night; it now steps 5s → 15s → 30s across a ~5-minute budget carried in
  `sessionStorage` (a full reload resets the script, so a local could not hold
  the count) and keyed on *which* rows are pending, so a newly-arrived
  submission gets a fresh budget rather than inheriting an exhausted one. When
  it stops it says so and offers **Check again** — going quiet would leave a
  settled queue and one that gave up watching looking identical.
### Internal
- Tests for the two paths this change made more complex but nothing asserted:
  a non-admin is refused the submission delete (the existing 403 tests in that
  file cover the listing and rescan routes, not this one), and an author's
  Library still renders — with no dangling row — after an admin purges their
  item, since the tombstone keeps its `entity_id` while the entity row goes.
- **A submission whose item is already deleted offers nothing, and says why.**
  The hard delete tombstones the submission and keeps its `entity_id` for the
  audit timeline, and `safe_to_remove_whole_item` answers "safe" for a missing
  entity — right for the purge reclaiming debris, wrong as a UI scope signal.
  So the detail page rendered *"entity gone"* beside a full item-wide delete
  button whose confirm itemised versions, bundles and votes that no longer
  existed, and its sibling tombstone hit a fallback claiming *"its history
  could not be read"* with a link to a page that 404s. Both now resolve to a
  scope that offers no delete and states that the item is already gone.
- **The destructive label no longer names installs it cannot have.** That
  branch is only reachable when nobody has the item installed — the confirm
  says as much — so "Delete item + all installs" overstated the reach. It
  reads **Delete this upload and its item**. A destructive label that
  overstates earns the same distrust the original "Delete" earned by
  understating.
- **A rejected first upload is no longer called "In review".**
  `pending_llm → blocked_llm` leaves the entity at `visibility_status
  ='pending'`, so a landed rejection read as still in flight — on the column
  added to stop this page misreporting state, and inconsistently with
  `blocked_inline`, which writes `hidden` and read "Quarantined". `pending`
  now splits on `entity_has_adverse_verdict` the same way `hidden` does:
  **Rejected, not published** vs **In review**.
- **The relative age actually renders.** It was overwritten on every load by
  the global `<time>` hydrator (`datetime.js`, bound on `DOMContentLoaded`),
  which runs after this template's inline script — so the column was absolute
  until an interval tick that, while the poll reloads at 5s, never came. The
  cell opts out with `data-hydrated="1"` (the documented convention, as in
  `chats.html`) and renders through `AgnesTime.formatRelative`, the file that
  calls itself the single source of truth for timestamps — which also brings
  the 7-day ceiling the hand-rolled copy lacked, so a year-old row stops
  reading "400d ago".
