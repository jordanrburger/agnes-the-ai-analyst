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
