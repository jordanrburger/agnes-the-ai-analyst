### Added
- **Share an artifact with individual people.** `PUT /api/sharing/artifact/{id}`
  accepts `users: [{email, level}]` — the desired set of direct grants at
  Reader, Commenter or Editor — and `GET`/`PUT` return them as `users`. For
  artifacts an omitted `group_ids` now leaves group sharing untouched (send
  `[]` to clear it), so a people-only request cannot revoke groups. Group
  grants, levels, direct grants and the data-token invalidation commit in
  one transaction. An unknown, deactivated or service account answers
  `422 unknown_user`; a person the live-data account does not cover is
  refused with `409 audience_exceeded` naming them — but a pure removal of
  people is always allowed, even if it leaves someone else uncovered.
  Ownership transfer now serialises with sharing, re-checks the live-data
  audience for the new owner, drops the new owner's own direct grant and
  invalidates data tokens.
- **People & access panel.** The artifact page's *People & access* section
  gains a **People with access** table next to **Groups with access** — an
  "Add person" type-ahead search (`GET /api/artifacts/people?q=&limit=`),
  a role per person, and a Remove control. Visible only to the owner and
  Admins, unlike the group list, since naming an individual is a step
  further than naming a group. `agnes artifact share --user EMAIL
  [--level …]` / `--remove-user EMAIL` (both repeatable) and MCP
  `artifact_share`/`artifact_unshare`'s new `users` argument reach the same
  direct grants from the CLI and MCP.
- **New grantees are told.** Sharing an artifact directly with someone (a new
  grant, or a level raised) now emails them — subject, role and reader link
  — when SMTP is configured, and messages their linked Telegram or Slack
  (Telegram takes priority when both are linked, so one message, not two).
  Removing or lowering access sends nothing; a delivery failure never fails
  the share. Until a grantee opens the artifact for the first time, it shows
  a "New" badge for them in *Shared with me*, independent of opt-in
  readership tracking.
- **Expiry for final artifacts.** A `final` artifact may carry `expires_at`;
  setting one on a `draft` is refused (`422 expiry_requires_final`), and
  every transition away from `final` clears it. A date-only input means the
  end of that day in UTC. Set or clear it with `agnes artifact settings <id>
  --expires YYYY-MM-DD|none`, through the settings API (`expires_at: null`
  clears it, distinct from an omitted field), or through the MCP settings
  tool, which clears it with the string `"none"` instead of `null`.
- **Status bars on the reader host.** Every artifact page now shows a
  small bar for what it needs to say: "Draft" (a small persistent badge by
  default, expanded on click/Enter/Space; "Mark as final" for Editors),
  "Expires on"/"Expired" for a final artifact with an expiry date, and "Data
  held" (with "Contact the author" and, when configured, "Agnes support")
  when a viewer-mode version's live data is on hold. A final artifact's
  expiry only shows a bar within `artifacts.status_bars.expiry_warning_days`
  (default 14 calendar days, UTC) of its last valid day; outside that window
  the reader menu's About row carries "Valid until {date}" instead. Both
  `expiry_warning_days` and the draft bar's `badge`/`full` mode
  (`artifacts.status_bars.draft`) are editable in `/admin/server-config`
  with no restart. The bar switches state on its own, without a reload, on
  the existing expiry timer, on a backgrounded tab becoming visible again,
  and (for held data) as the artifact's live-data manifest changes. A later
  change is announced through a polite screen-reader region; a hidden
  print-only line keeps a plain-text summary on paper even when the bar is
  collapsed. The owner's email and the held bar are shown only to
  signed-in readers.
- **Presentation mode for artifacts.** A reader can present any artifact as
  slides from the reader menu ("Present") or by opening its link with
  `#present`/`#present=N`. Slides come from explicit `class="slide"` marks
  when the author used them, otherwise from `<hr>` runs or headings, falling
  back to one scrollable slide. Right/Space/PageDown, Left/PageUp and
  Home/End move between slides; Esc leaves full screen first, then the
  presentation. The draft and expiry bars collapse to a corner text badge
  while presenting; the "Data held" bar does not — it stays a full bar,
  since a viewer-mode hold is a security condition rather than merely
  informational.
- **Per-artifact presentation setting.** A new `presentation` setting — `off`
  | `available` (default, today's behaviour) | `start` — controls whether the
  reader menu offers "Present" at all and whether the reader link opens
  straight into presentation mode. Set it with `agnes artifact settings <id>
  --presentation off|available|start`, the settings API, MCP
  `artifact_settings`, or the new "Presentation" select on the detail page.
- **Bundled, self-hosted design-system fonts.** The reader host now serves
  nine web font families (Archivo, Crimson Pro, IBM Plex Mono, IBM Plex
  Sans, Inter, JetBrains Mono, Manrope, Nunito, Source Serif 4) at
  `GET /_static/fonts/fonts.css`, so a design system or artifact can load
  them with no request to a third-party font provider. The ten starter
  design systems now reference the bundled stylesheet instead of
  `fonts.googleapis.com`.
- **A "For readers" panel on the artifact page** holds the Presentation
  setting and the reader-menu switch; Lifecycle keeps status and expiry.
