### Removed
- **BREAKING** **The legacy corporate memory store is gone.** Knowledge items, their votes, dismissals,
  contradictions, duplicate hints, verification evidence and memory follow-ups no longer exist, and an
  Alembic revision drops their Postgres tables. Nothing is imported into the rebuilt store. Corporate memory
  is now only the rebuilt one behind the `corporate_memory_v2` switch: an active memory item reaches you when
  it is shared with everyone or one of your groups and sits in a memory domain granted to you. While the
  switch is off, or on the DuckDB backend, no corporate memory is delivered: the bundle is empty and
  `agnes pull` writes empty domain bundles. Memory domains and their grants stay.
- **BREAKING** **The legacy memory API is removed**: `GET`/`POST /api/memory`, every per-item route
  (`/vote`, `/dismiss`, `/personal`, `/provenance`), `/api/memory/my-votes`, `/my-contributions`, `/stats`,
  `/tree`, `/api/memory/items/{id}/mark-mandatory` and `/mark-unmandatory`, and every `/api/memory/admin/*`
  route except `detection-runs` (approve, reject, revoke, mandate, edit, batch, bulk-update, bulk-reject,
  pending, audit, contradictions, duplicate candidates and the per-item `GET`/`PATCH`). Review the rebuilt
  memory through `/api/memory/proposals` and `/api/memory/items` instead.
- **BREAKING** **`POST /api/admin/run-knowledge-migration`, `POST /api/admin/memory-domains/{id}/items` and
  `DELETE /api/admin/memory-domains/{id}/items/{item_id}` are removed**, and `POST /api/admin/memory-domains`
  no longer accepts `content`/`content_title` to seed a first item. The Studio "Corporate Memory Builder"
  creates a domain only.
- **BREAKING** **Memory follow-up chips are gone**: `GET /api/chat/sessions/{id}/next-actions/memory` is
  removed and `POST …/next-actions/accept` accepts only `source: "model"`. The model's own suggested actions
  under an answer stay.
- **BREAKING** **The whole `corporate_memory:` section of `instance.yaml` is retired** and no longer shown in
  `/admin/server-config`: `distribution_mode`, `approval_mode`, `auto_publish_min_confidence`,
  `review_period_months`, `notify_on_new_items`, `extraction.model`, `domain_owners` and `domains`. A value
  still in an instance's file is ignored. The NER model now reads only `extraction.model`.
- **BREAKING** **The legacy memory CLI is removed**: `agnes admin memory tree`, `edit`, `bulk-edit`,
  `approve`, `reject`, `revoke`, `require`, `unrequire`, `stats` and `duplicates`, and
  `agnes admin memory-domain add-item` / `remove-item`. Use `agnes admin memory proposals` and
  `agnes admin memory items`.
- **The legacy memory pages are reduced.** `/corporate-memory` sends you to the Memory listing, or shows it
  with its empty state when no domain reaches you, `/admin/corporate-memory` is now only the memory domains admin, and a domain page lists the active memory
  items you receive, without votes or dismissals. The "Memory items pending" admin card and its Inbox
  notifications are gone.

### Changed
- **BREAKING** **Memory domain responses changed shape.** Items in `GET /api/memory/domains/{slug}` and the
  Library's memory domain detail carry `id`, `title`, `content`, `status`, `revision` and `audience`, with
  no `required_count`. `GET /api/memory/overview` drops `required_count` and `pending_review_count`, and the
  admin data packages overview drops `required_count`. Domain item counts everywhere count active memory items.
- **A grant on a single memory item now points at the rebuilt store.** Existing grants on legacy items are
  removed by the migration.
