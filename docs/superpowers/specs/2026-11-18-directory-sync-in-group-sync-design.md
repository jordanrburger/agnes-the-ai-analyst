# Sources of people and one directory sync (TEAG-1705 W11)

## Intent

The People directory is fed from several sources:

- file imports, API imports and scheduled jobs;
- SCIM pushes;
- admin edits;
- the identity providers (Okta, Google Workspace, Microsoft Entra).

Today every source is roughly equal: any of them can add people, and a person leaves only when every source that knows them agrees.

On 18 Nov 2026 the product owner settled the model. It is recorded in the design artifact, section 7, "Zdroje lidí: priority a nastavení" (v27):

- **An HR system is the main source of people.** It reaches Agnes through an import, a job or SCIM, later from a separate service app.
- **Okta, Google and Microsoft only supplement it.** They pair accounts with people and fill empty fields.
- **The admin chooses the main source.** Without one, everything works as today, so a small company without HR still gets a directory from its identity provider.

Separately, Agnes reads each identity provider twice today. Group sync reads the user record and throws the profile away, and a second, scheduled directory sweep reads everyone again on its own clients and clock. The owner wants that done once, inside the group sync Agnes already runs. He added one hard requirement: it must be described well, including when a permission is missing. An admin must never have to guess why titles or managers are empty.

## The agreed model

| Rule | With a main source chosen | Without a main source |
|---|---|---|
| **Who is in the directory** | The main source and every source an admin added (import, job, SCIM), for example a contractors CSV. Okta, Google and MS add nobody. | As today: sync adds people too. |
| **Departure** | The source that added the person decides: HR for HR people, their CSV for contractors. An account disabled in Okta is only a Review notice ("disabled in Okta, active in HR"). | As today: a departure when every source that knows the person agrees. |
| **People only in Okta, Google or MS** | Not in the directory. Review lists them under "Only in Okta", where the admin can "add to the directory" (the admin then holds the person) or "ignore". Anyone with an Agnes account is still found by People search as "outside the directory". Access never changes. | In the directory. |
| **Field values** (unit, manager, title, name) | Admin edit, then the main source, then the other sources in order, then Okta, Google and MS. | The same, without a main source. |
| **An empty field** | It means "unknown": the next source in order fills it. An admin can name, per source, the fields that source holds even when empty; nobody else fills those. An admin edit always wins. | The same. |
| **Primary email** | From the main source. For people outside it, from the highest source in order. | From the highest source in order. |
| **Choosing or changing the main source** | A preview first, as for an import: how many people move to "Only in Okta", and whose departure and primary email change. Then a confirmation. | — |

| Setting | Where | Default |
|---|---|---|
| Main source of people | Directory → Sources, with a preview | none |
| Source order | Directory → Sources, one list: the main source pinned on top; below it imports, jobs and SCIM, ordered with arrows; at the bottom a group "Okta, Google and MS only fill in", ordered among themselves. It replaces `directory.sources.<provider>.rank` in `instance.yaml`. | order of adding |
| Fields held even when empty | Per source: unit, manager, title, name | none |
| Sync from Okta, Google and MS | Directory → Sync: on/off, the company-wide pass interval, a custom provider address | off |
| Grace period after a departure | Directory → Sync | 30 days |
| Mass-removal guard | Per import | 20% |
| A missing permission | Directory → Sync, the group-source page, CLI, MCP and an admin banner | — |

## Goals

1. **The model above, end to end**, on every surface: REST, CLI, MCP, web and docs.
2. **One sync per provider.**
   - **Per person:** group sync keeps the profile it already receives and writes it to the directory in the same run.
     - Okta: no extra call.
     - Entra: the same `/users/{id}` call with a wider `$select` and `$expand=manager`.
     - Google: one `users.get` call.
   - **Company-wide:** the pass that sees people who never signed in, renames and status changes moves into the group-source code. It uses the same clients, token cache and credentials, including Google keyless domain-wide delegation.
3. **A missing permission is visible everywhere an admin looks, in plain words.** Each report says:
   - what still works and what does not;
   - the exact permission;
   - where in the provider's console to grant it;
   - what to paste.
4. **Dead per-person directory code from the port is deleted:**
   - `directory_sync/okta.py`, `entra.py` and `google.py` `read()`;
   - `OktaClient.get_profile`;
   - `GraphClient.get_org_profile`;
   - `directory_pg.record_sync_profile` and `mark_sync_stale`.

## Non-goals

- No HR vendor connector; HR systems arrive later as service apps.
- No change to what a group membership grants, and no change to SCIM's protocol.
- No new rollout switch. Everything sits behind `features.people` and `directory.sync.enabled`, which this unreleased stack already has.

## Anti-goals (a failure even if it works)

- **Choosing a main source loses data.** People held only by a provider are kept with their ids, aliases and history, and switching the main source off brings them back unchanged.
- **The profile part slows down or breaks group sync.** A refused or failed profile read never stops groups from syncing and never signs anyone out.
- **An instance with directory sync off makes a call or request it did not make before:**
  - no wider `$select`;
  - no `$expand`;
  - no Google `users.get`;
  - no new token scope.
- **One missing permission floods logs, audit or the UI.** It is recorded once per provider and cleared on the next good read.

## Approaches considered

### The main source

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | The admin chooses the main source. | Explicit and visible, one setting more. | **Chosen by the owner** |
| B | Automatic: any import or SCIM source with people makes the identity providers supplementary. | No setting. But a five-row test CSV flips the whole company, and an Okta-driven SCIM source would count as HR. | Rejected |

### The sync

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Fold both parts into group sync: the profile rides on the group fetch, and the company-wide pass becomes a group-source job. | One clock and one set of credentials. The "never break groups" rule must be enforced. | **Chosen** |
| B | Keep a separate directory sync that shares clients. | Still two runs per person. The owner rejected this. | Rejected |
| C | Per-person reads only. | People who never sign in, and status changes, are never seen. | Rejected |

## Design

Two pull requests, stacked on W10.

### W11a: sources of people

**State.** One Alembic revision on `org_sources`:

- `main boolean NOT NULL DEFAULT false`, with a partial unique index where it is true;
- `held_empty text[] NOT NULL DEFAULT '{}'`, a subset of `unit`, `manager_email`, `title`, `name`;
- `rank` is used for every kind, including the existing `sync:<provider>` rows.

The main flag is state of a source row, not an `instance.yaml` key. It is changed only through the audited preview-and-confirm action, and removing the source clears it in the same transaction, the same way `rank` already lives on the row. The `directory.sources.<provider>.rank` key is dropped from the settings layout, `admin.py` and the docs; the stack is unreleased, so no value needs carrying over.

**Field values** (`src/directory/derive.py` `_pick`):

- The admin edit wins.
- Then the source rows in order. The main source comes first, then `rank`, then name.
- A present but empty field moves on to the next source, unless that source lists the field in `held_empty`; then it stops there, empty.
- Then the provider rows in their own order.
- This replaces today's rule, where the first import with the column stops the search even when its value is empty.

**Who is listed.** `resolve()` returns nothing for a person held only by provider rows while a main source exists, the same way `past_grace` hides a person today.
- "Added by an admin" means only the explicit "add to the directory" action: a new admin-edit field `included`.
- A plain field edit (a corrected title, for example) does not keep a provider-only person listed. The preview counts such people separately, so the admin sees them before confirming.

*(Call made after the builder check.)* The person row, its identities and its aliases stay, so switching the main source off restores them.

**Pairing** (`src/directory/pairing.py`) does not change.

- A provider row that matches nobody still creates a person, with identities and aliases, as today.
- While a main source exists, that person is simply not listed (see "Who is listed") and shows in "Only in Okta".
- When the main source later sends the same person, pairing finds them by provider id, employee id or alias. Switching the main source off needs no re-pairing pass.

*(Call made after the builder check.)*

**Departure** (`recompute_departure`). With a main source, the deciding holder is the highest source in order that holds the person and is not a provider:

- **Main source or SCIM:** `employment_status = 'terminated'`.
- **Import:** the row is gone.
- When the deciding holder drops the person, the next one decides.
- With none left, the person becomes `departed` with the grace period and shows in the Departed list.
- **The removal path changes.** Today an import removal deletes the row and the person vanishes at once, without `departed_at`. From now on, an import or SCIM removal keeps the row with a `removed_at` stamp until the grace period ends, and `recompute_departure` treats a removed row as "left". The same applies without a main source. It is a stricter version of today's behaviour on an unreleased stack. *(Call made after the builder check.)*
- **Which sources can be the main one:** any import, API, job or SCIM source.
  - An import signals a departure only by the person missing from it. No status column is added to imports in this change; SCIM carries a status.
  - **An admin-held person** (added through "add to the directory") leaves through a new Review action, "mark as left", which also gets the grace period.
  - If an admin-held person later appears in the main source, the main source decides from then on, being higher in order. *(Call made after the builder check.)*
- Provider status never departs the person.
- A provider that reports `disabled` or `deleted` for an active person adds a Review notice instead ("disabled in Okta, active in HR").

**Primary email.** `may_set_primary_email` puts the main source first in `source_order`.
- Confirming a main source renames nobody at once.
- The preview predicts whose primary email will change. The change happens when the main source next writes that person: an import row, or a SCIM push, paired by provider id, employee id or alias. The old address becomes an alias, as in today's rename path.
- An import used as the main source may rename only a person it paired by employee id or alias, never by the email itself.

*(Call made after the builder check.)*

**Review.** Two new lists:

- **"Only in Okta / Google / Microsoft":** people held only by provider rows while a main source exists. Two actions:
  - "add to the directory" creates an admin hold, and the admin then decides the departure;
  - "ignore" is a dismissal stored with the admin edits, so the person leaves the list until a provider reports a change.
- **"Disabled in the provider, active in the source":** the notices from the departure rule.

**Surfaces:**

- **REST:**
  - `GET` and `PUT /api/admin/directory/main-source`. The `PUT` takes `source` (or `null`) and the `plan_id` of a preview.
  - `POST /api/admin/directory/main-source/preview`, which returns counts and samples: people moving to "Only in Okta", departures that change, primary emails that change.
  - The existing `PATCH /api/admin/directory/sources/{source}` takes `rank` for every kind, including `sync:<provider>`, and `held_empty`.
  - The review lists come through the existing Review endpoints.
- **CLI:** `agnes admin directory main-source show|preview|set`, plus `source update --held-empty`.
- **MCP:** read and preview tools. Setting the main source stays off MCP, as creating a source does today, with the exemption documented.
- **Web:**
  - Directory → Sources gets a "Main source" picker with the preview dialog and one ordered list with the provider group at the bottom.
  - Each source panel gets "Fields held even when empty".
  - Review gets the two lists.
- **Audit:** `directory.main_source_set`, `directory.source_held_empty`, `directory.review_include` and `directory.review_ignore`.

### W11b: one sync, and plain reports of missing permissions

**Per-person read.**

- **The result type.** `FetchResult` (`app/auth/group_sources/types.py`) gets an optional `person: ListedUser | None` on `Groups`. The shape is the one the company-wide listing produces.
- **How each provider fills it,** only while directory sync is on and the provider has no custom address:
  - **Okta:** keep the user object of `get_user` and of the login search. In group mode, keep the full profiles that `GET /groups/{id}/users` already returns under `okta.groups.read`.
  - **Entra (app credentials):** `get_listing_record`.
  - **Entra (delegated sign-in only):** no profile; the people part reports "not configured, add the Entra Group Source app credentials with User.Read.All".
  - **Google:** one `users.get` on the group-sync credentials.
- **Writing it.** After the groups are applied in `_fetch_and_apply`, the profile goes through the one-person write path, off the group-sync thread because it takes the directory advisory lock.
  - An error is recorded against the provider's directory state, never re-raised into group sync, and never moves the company-wide clock.
  - A `UserGone` from group sync writes nothing to the directory. Okta's suspended status, a login conflict and a failed login search are not departures. Status changes come from the company-wide pass.

**Company-wide pass.**

- The Entra delta, the Okta `lastUpdated` search and Google's `users.list` with `showDeleted` move next to their group sources, onto the group-source clients.
- The scheduled job keeps its `org_sources` clock, cursor, `interval_minutes`, `departure_grace_days` and the empty-listing refusal.
- **Okta group mode:** the listing asks for `okta.users.read` on its own token request. Without the grant, the people part is `partial` ("people in the mirrored groups only").
- **Google:** the listing uses the group-sync credential path, so keyless delegation works.
- **Custom addresses:** `base_url` and `login_url` stay and apply to this pass and to photos.

**Reporting a missing permission.** One map per provider next to `MISSING_SCOPE` holds the permission, where to grant it and what is missing without it. REST, CLI, MCP, the web and the docs all read that map.

| Provider | Permission | Where to grant it | Without it |
|---|---|---|---|
| Entra | `User.Read.All` (application) | App registrations → API permissions → Microsoft Graph → Application → User.Read.All → Grant admin consent | No titles, managers, units or status changes from Entra; no "Only in Entra" list |
| Okta | `okta.users.read` | Applications → the Agnes app → Okta API Scopes → Grant | The same for Okta; in group mode, only people in the mirrored groups |
| Google | `https://www.googleapis.com/auth/admin.directory.user.readonly` | Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope | The same for Google |

- **Google client id.** The Google row names the service account and, when a key is stored, its client id. With keyless delegation it says where the numeric id is: Google Cloud console → IAM → Service accounts → the account → "OAuth 2 Client ID".
- **The status.** `GET /api/admin/directory/sync` reports per provider a `groups` part and a `people` part. Each part has:
  - a `state`: `ok`, `partial`, `missing_permission`, `error`, `off` or `not_configured`;
  - `missing_permission`, `where_to_grant` and `without_it`;
  - the provider's own words.
- **Who shows it.** The CLI `sync status`, the MCP `admin_directory_sync_status`, the web Sync tab and the group-source page ("Groups: syncing. People: Okta refused the read…") all show the same report.
- **The banner.** The Directory admin signal banner names a missing permission until the next good read.
- **Recording and audit.** A missing permission is stored once per provider, and audited once when it appears and once when it clears.

## Constraints

- **CLAUDE.md rules.** No comments in code. Route auth and audit posture on every new route. REST, CLI, MCP and docs change in the same PR.
- **Words.** Glossary terms for "main source", "Only in Okta" and "fields held even when empty" are added to `GLOSSARY.md`.
- **On-prem parity.** No new cloud dependency. The Google SDK use is already approved (18 Nov, #7678).
- **Docs:**
  - `app/user_docs/admin-directory.md`: the model table, the settings, and per provider the clicks to grant the permission and what the Sync tab shows before and after.
  - `docs/auth-group-sources.md`: group and directory permissions side by side.
  - Also `docs/CONFIGURATION.md`, `docs/api-reference.md`, the C4 model and a changelog fragment per PR.
- **Tests:** basic coverage of each rule in the model table, the preview counts, `held_empty`, the departure rule with two holders, and the anti-goals:
  - no extra request with sync off;
  - a failed profile read while groups apply;
  - one record per provider;
  - Okta group mode with and without `okta.users.read`;
  - Google keyless listing.

## Left to the builder

- File layout of the moved listing functions, and whether `directory-sweep` keeps its worker kind name.
- Pydantic field names under the `groups` / `people` split, and the preview's response shape.
- The exact web layout inside the existing archetypes.
- Whether the review dismissal lives as an admin-edit field or its own small table.
