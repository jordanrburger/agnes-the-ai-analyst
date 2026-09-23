### Added
- **Artifacts.** Publish a self-contained HTML or Markdown document from chat,
  a Library file, the CLI (`agnes artifact`) or an agent (MCP `artifact_*`
  tools) to a stable link on a dedicated reader host (`artifacts.host`), with
  numbered versions, a pinnable head, draft/final lifecycle, trash/restore/
  purge, link rotation, Markdown export and versioned design systems. Blobs
  live in an S3-compatible bucket (`artifacts.object_store.*`, GCS supported),
  metadata in Postgres (Postgres-only). Off by default (`artifacts.enabled`);
  a startup guard refuses to boot a misconfigured or DuckDB-backed instance
  with the feature on. See `docs/artifacts.md`.
- **Roles and sharing.** An owner shares an artifact with groups as *Reader*
  (reads), *Commenter* (reads and comments) or *Editor* (publishes versions,
  changes settings, moderates comments); the owner and Admins are Editors.
  Who can open the link is one of: a public link, everyone signed in, or only
  the shared groups. External sharing is a public link with an optional
  password — a password protects public links only (`409
  password_requires_public_link` otherwise), and owners, Editors and Admins
  skip it on their own link. `external_access: deny` turns public links off.
  Only Editors publish versions.
- **Comments.** One comment model with two kinds: a *passage comment*
  anchored to a quote on the review page, and a *document comment* — Markdown
  up to 200 KB about the whole version, what an assistant typically sends.
  Every comment is open, addressed (in vN) or dismissed, set by an Editor; its
  author may withdraw it. Two switches decide who may comment (anyone who can
  open it, or only Commenters and Editors) and who sees comments (everyone, or
  each person their own while Editors see all). Available on the review page,
  the artifact's *Comments* panel, REST (`/api/artifacts/{id}/comments*`,
  reader host `/p/{share_id}/comments*`), `agnes artifact comment|comments|
  comment-status` and MCP `artifact_comment*`.
- **Reader host.** A second, host-routed surface serving `/p/{share_id}` under
  a sandboxed CSP that gives every artifact an opaque origin, with a one-time
  session handoff (no main-origin cookie ever reaches it), password unlock, a
  review page with server-side anchor verification, a reader menu (with *Sign
  out of the reader host*) and its own "Nothing to read here" page. A reader
  session opened while an Admin is viewing Agnes as another user follows that
  view-as and is read-only.
- **Web UI.** An `/artifacts` list with *Mine*, *Shared with me* (grouped by
  the group it reached you through), *All I can see* and, for Admins, *All on
  instance*; server-side search over title, owner, summary, keywords and your
  tags; filters, sorting and paging; a Trash view with Restore; opens and
  readers per row; and, when a view is empty, a landing page of six everyday
  uses with ready-to-copy prompts. The artifact page has *People & access*,
  a *Who sees what* card (reach, and whose access fetches live numbers, with
  a warning when sharing exceeds it), versions with a compare modal (line
  diff with changed blocks highlighted and a side-by-side rendered view from
  single-use embed codes, `POST /api/artifacts/{id}/embed-codes`), Comments,
  Data, Access analytics, Notifications and Lifecycle — every section folds to
  a one-line status, with *Expand all / Collapse all*, and long lists page. A
  design-systems gallery, and a *Publish* action on chat and Library files.
  The Library's uploaded-file "Artifacts" section is renamed "Files".
- **Summaries, keywords and personal tags.** Each version may carry a one-to-
  two-sentence summary and up to 20 keywords, shown in the list and used for
  search; its author or an Editor can edit it or press *Generate with AI* for
  a suggestion from the instance's server-side model (`POST
  /api/artifacts/{id}/versions/{n}/summary/suggest`, `agnes artifact summary
  --suggest`, MCP `artifact_suggest_summary`). With
  `artifacts.summaries.llm_enabled` — switchable in `/admin/server-config` →
  *Artifact summaries* — a version published without a summary gets one from
  the `artifacts-summarize` worker job, recorded in the LLM cost ledger.
  Private per-user tags work as folders on `/artifacts` (`agnes artifact
  tag|tags`, MCP `artifact_tag`).
- **Agents understand artifacts.** Every command and single-artifact MCP tool
  accepts an artifact id, share id, reader link or page URL (`GET
  /api/artifacts/by-share/{share_id}`). Served documents carry a short "For AI
  assistants" note; the reader host serves `/context`, `/llms.txt`, `/skill`
  and `/agent`, and a caller who cannot read an artifact gets instructions
  (Markdown for an assistant, a sign-in page for a browser) instead of a bare
  error. The built-in `artifact-publisher` plugin (publisher, live-data and
  collaboration skills plus an `artifacts-assistant` subagent) is granted to
  Everyone as required.
- **CLI and MCP parity.** Everything the UI does is available as `agnes
  artifact …`, `agnes design-system …` and `agnes admin artifacts
  usage|transfer|gc|audience`, and as the `artifact_*`, `design_system_*` and
  `admin_artifacts_*` MCP tools; only the rendered side-by-side comparison is
  browser-only (`agnes artifact diff` gives the text diff).
- **Starter design systems.** Ten bundles ship under
  `docs/examples/design-systems/`; an Admin installs them in one click
  (`POST /api/admin/design-systems/import-examples`, idempotent by slug).
- **Operations.** Three garbage-collection job kinds
  (`artifacts-blob-delete`, `artifacts-reserved-expire`,
  `artifacts-reconcile`) run daily and on demand. The bundled `Caddyfile`
  gains an optional reader-host site, enabled by `AGNES_ARTIFACTS_HOST` in
  `.env`, with its own Let's Encrypt certificate and the framing and content
  headers left to the app (setting only `artifacts.host` in `instance.yaml`
  does not reach the proxy — see `docs/artifacts.md` → *DNS and TLS*). With
  `artifacts_enabled`, the Terraform `customer-instance` module provisions a
  per-instance bucket, HMAC key and scoped IAM, and writes
  `AGNES_ARTIFACTS_ENABLED`, `AGNES_ARTIFACTS_HOST` and the object-store
  settings into every VM's `.env` that resolves a reader host: the
  module-wide `artifacts_host` applies to the prod VM, a dev VM opts in with
  its own `dev_instances[].artifacts_host`, each VM stores objects under its
  own prefix (`agnes/artifacts/<vm name>`), a new `artifacts_hosts` output
  lists the host per VM, and plan fails when two VMs claim one host or a
  host equals a VM's `domain`.

### Internal
- Postgres-only data layer under the A3 ratchet: Alembic revisions
  `0148_artifacts` through `0156_artifact_comments_unified`, one
  `ArtifactsService` owning every state transition so REST, the reader host,
  the CLI and MCP enforce the same rules and quotas.
