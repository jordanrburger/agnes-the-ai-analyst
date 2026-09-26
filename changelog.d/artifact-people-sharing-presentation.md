### Added
- **Presentation mode for artifacts.** A reader can present any artifact as
  slides from the reader menu ("Present") or by opening its link with
  `#present`/`#present=N`. Slides come from explicit `class="slide"` marks
  when the author used them, otherwise from `<hr>` runs or headings, falling
  back to one scrollable slide. Right/Space/PageDown, Left/PageUp and
  Home/End move between slides; Esc leaves full screen first, then the
  presentation.
- **Share an artifact with individual people.** `PUT /api/sharing/artifact/{id}`
  accepts `users: [{email, level}]` — the desired set of direct grants at
  Reader, Commenter or Editor — and `GET`/`PUT` return them as `users`. For
  artifacts an omitted `group_ids` now leaves group sharing untouched (send
  `[]` to clear it), so a people-only request cannot revoke groups. Group
  grants, levels, direct grants and the data-token invalidation commit in
  one transaction. An unknown, deactivated or service account answers
  `422 unknown_user`; a person the live-data account does not cover is
  refused with `409 audience_exceeded` naming them. Ownership transfer now
  serialises with sharing, re-checks the live-data audience for the new
  owner, drops the new owner's own direct grant and invalidates data tokens.
- **A direct grant surfaces on the artifacts list, not just in the API.**
  `GET /api/artifacts` and the `/artifacts` list page mark a row
  `shared_directly` and reachable through it, even when the caller holds no
  group grant on it at all. The "Shared with me" list groups such a row
  under its own "Shared with you directly" band instead of the Everyone
  band, and shows a "New" badge until the caller first opens it. An
  artifact shared with people only, no group, now reports its sharing
  visibility as "shared" rather than "private". A person shared with
  directly at Editor sees every open comment thread, exactly like a group
  Editor does.
