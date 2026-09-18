### Changed
- **A report is now named by its support-tracker key and classified by the
  tracker's triage category, on every surface.** `/me/issues` and
  `/admin/issues` show `external_key` once the outbound send has landed and
  fall back to `#42` until then, so nothing implies a ticket exists while the
  report is still in the outbound queue; the drawer keeps the local `#42` in
  view whenever its title is showing a key, because that is the id
  `agnes issue show` accepts. The old **Kind** column is now **Category**
  and renders `external_category`, and it is left off the table entirely on
  an instance with no support tracker configured to push, since the inbound
  push is the only thing that ever writes one. `agnes issue list` and
  `agnes admin issue list` gained `TICKET` and `CATEGORY` columns in place of
  `KIND`, and both `show` commands lead with `#42` before naming the key and
  the category.
- **The operator chat mirror no longer prints a classification.** Its
  headline was `New issue #42 (bug) …` on every message once no caller sent a
  kind; it now reads `New issue #42 from <reporter>`.

### Removed
- **BREAKING** The kind picker is gone from every input surface: the four
  radios in the "Report a problem" dialog, `agnes issue report --kind`, and
  the `kind` argument of the `report_issue` MCP tool on both servers.
  `agnes issue report --kind bug` now exits 2, and an MCP client passing
  `kind` fails argument validation on either transport. Removed rather than
  deprecated-and-ignored on purpose: a flag that is silently dropped is worse
  than one that is gone, because the caller believes the classification they
  typed is on the report. Reporters picked it unreliably; the classification
  that counts is the one applied during triage in the support tracker.
  `POST /api/issues` still accepts `kind` and the column is unchanged
  (`NOT NULL`, default `bug`), so the REST API is not affected and
  programmatic callers can still set it.
- **`issue.kind` is off the outbound support-tracker contract.** `post_file`
  no longer sends it. The receiver never mapped it to anything — there is no
  kind-to-request-type mapping — and all it did was head the ticket's context
  blob with `kind: <value>`, which with the picker gone would have read
  `kind: bug` above every feature request. No `CONTRACT_VERSION` bump: the
  field was always read with an optional-string reader, so an absent one has
  always been a supported shape.
