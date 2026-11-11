### Changed
- **An artifact says which spaces it's in on one line (with Spaces on).** The artifact page and the
  editor's Space tab show "In Finance handbook and Team policies", each name linking to that space's
  page, instead of one band per space; managing a space happens on the space's own page. Spaces call the
  space's own page the "Space home" everywhere and what a space holds "artifacts": "Add artifacts",
  "Artifacts in this space", "No artifacts yet". The New space dialog is in sentence case.
- **Add artifacts on a space's page looks and works like Add to space in the Artifacts list.** Ticked rows
  are already in the space, unticking removes, and the button names the change ("Add 2 artifacts",
  "Add 1 · remove 1"). Removing an artifact from a space no longer asks first; the toast offers Undo
  instead, and Undo puts the artifact back in its old place and group in a curated space home.
- **Space counts include artifacts you can't open.** Cards, the list and the pickers say
  "4 artifacts · 1 you can't open". The list API, the `artifact_list` tool and `agnes artifact list` count
  every artifact in a space in `space_member_count` (trashed ones left out) and add `space_locked_count`;
  `GET /api/artifacts/{id}/space-members` and `GET /api/artifacts/{id}/spaces` add `locked_count`.

### Fixed
- **A space can't end up inside itself.** Adding a space to one of the spaces it already contains, directly
  or further down, answers `409 space_loop` with the reason, and the pickers grey that row out with
  "Already inside this one". `PUT /api/artifacts/{id}/space-members/{member_id}`, the
  `artifact_space_member_add` tool and `agnes artifact space add --group-label` take an optional
  `group_label`.
