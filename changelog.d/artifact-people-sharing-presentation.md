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
  `agnes artifact share --user EMAIL [--level …]` / `--remove-user EMAIL`
  (both repeatable) and MCP `artifact_share`/`artifact_unshare`'s new
  `users` argument reach the same direct grants from the CLI and MCP.
- **New grantees are told.** Sharing an artifact directly with someone (a new
  grant, or a level raised) now emails them — subject, role and reader link
  — when SMTP is configured, and messages their linked Telegram or Slack.
  Removing or lowering access sends nothing; a delivery failure never fails
  the share.
- **Status bars on the reader host.** Every artifact page now shows a
  small bar for what it needs to say: "Draft" (with "Mark as final" for
  Editors), "Valid until"/"Expired" for a final artifact with an expiry
  date, and "Data held" (with "Contact the author" and, when configured,
  "Agnes support") when a viewer-mode version's live data is on hold. The
  expiry bar switches from "Valid until" to "Expired" on its own, without a
  reload, and the held bar follows the artifact's live-data manifest.
