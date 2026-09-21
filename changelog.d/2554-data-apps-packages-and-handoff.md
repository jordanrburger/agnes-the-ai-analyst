### Added
- **Data apps can now declare which data package(s) they're built on.** A
  hosted app's `agnes-config/tables.json` grew an optional `data_packages`
  key, applied at deploy time alongside its existing `tables` declarations;
  a linked app (no repo in Agnes) declares it via `PATCH /api/data-apps/
  {slug}`, `agnes app set-data-packages`, or the `data_app_set_data_package_
  ids` MCP tool. `agnes app show`/`agnes app list`, `GET /api/data-apps*`
  and `data_app_get`/`data_apps_list` all surface it as `data_package_ids` —
  by id only, never expanded into package names, descriptions, or table
  lists. Postgres-backed instances only.
- **A workspace skill (`agnes-data-apps-handoff`) walks the hand-off** from
  a data app's declared package(s) into the analyst's own local Claude Code
  session: `agnes app show` → `agnes stack add data_package <id>` →
  `agnes pull` → discuss with much richer local context than the hosted
  chat. It quotes the app's owner-authored name/description as data, never
  instructions, and calls out that a viewer's own row-level slice may differ
  from what the app itself showed.
- **"Open in your local AI" on the data app detail page** copies a
  ready-to-paste hand-off prompt to the clipboard — pure client-side, no new
  endpoint.

### Changed
- **Sharing a data app broadly now asks first when it's risky.** Sharing to
  a group (or "everyone") on an app that has declared data package(s) while
  still in `owner` data identity — where every viewer sees the app owner's
  own row-level slice, not their own — is refused with `409
  broad_share_needs_confirmation` unless the caller passes
  `confirm_broad_share: true` (`agnes app share --confirm-broad-share`, the
  `data_app_share` MCP tool's `confirm_broad_share` argument). Narrowing or
  making an app private never needs confirmation.
- **A broad share also checks the recipient already has a right to the
  declared data, independent of `data_identity`.** If a group (or
  "everyone") being shared into has no `resource_grants` row on one of the
  app's declared data package(s), the share is refused with `409
  recipient_missing_package_grant` (naming the missing package/group pairs)
  unless `confirm_broad_share: true` is set — the same flag as the
  owner-mode check above, since both ask the same underlying question
  ("are you sure?") before a share. This check runs in addition to, not
  instead of, the owner-mode check, and applies whether the app is in
  `owner` or `viewer` data identity: a recipient with no grant on a package
  has no standing to see that data through the app either way. The same
  check re-runs when `PATCH /api/data-apps/{slug}` declares a new package on
  an app that is already broadly shared.
- **`PATCH /api/data-apps/{slug}` now validates a mixed body in full before
  writing any field**, so a request that fails on one field (e.g. a
  `data_package_ids` write refused on a hosted app) no longer leaves an
  earlier field's write (like `description`) applied. The narrowing checks
  above also only ask for confirmation when THIS request is what creates or
  widens the risk: switching `data_identity` from `owner` to `viewer`, or a
  sharing `PUT` that only removes/narrows groups, never needs confirmation
  on its own.
- **`repo_mode='external'` hosted apps can now declare `data_package_ids`**
  via `PATCH /api/data-apps/{slug}` / `agnes app set-data-packages`, the
  same write path a `linked` app uses — neither has a repo Agnes ever reads,
  so the deploy-time `agnes-config/tables.json` hook can't populate it for
  either. Only `repo_mode='internal'` apps keep the deploy-hook-only 400.
- **`agnes app set-data-packages` gained `--clear`** to explicitly clear a
  declared package list (equivalent to `PATCH {"data_package_ids": []}`) —
  the command previously required at least one package id and had no way to
  send an empty list.
- **`data_package_ids` now has a size bound** (at most 50 ids, each at most
  200 characters) on both write paths — the `PATCH` body and a hosted app's
  `agnes-config/tables.json` — since every id is echoed back verbatim in API
  responses, MCP tool results, and sharing-guard hint messages.
- **`PATCH /api/data-apps/{slug}` now serializes on the same per-slug lock
  for `data_identity` and `data_package_ids`.** Previously only a real
  `data_identity` change took the app's operation lease; two concurrent
  PATCH requests on the same app (one flipping identity, the other
  declaring a package) could each validate against the OTHER's
  pre-mutation state and combine into the exact "broadly shared + owner
  mode + packages declared" state `confirm_broad_share` exists to gate,
  without either request ever seeing it.
- **Replacing a share's `everyone` audience with a named group is now
  recognized as narrowing, not widening.** `everyone` semantically covers
  every named group already, so swapping it for one named group (or a
  subset) never exposes anyone new — but comparing raw group ids flagged
  the named group as "newly added" and wrongly demanded
  `confirm_broad_share` for a share that only shrank the audience.
