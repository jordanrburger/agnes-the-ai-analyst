# Directory sync inside group sync (TEAG-1705 W11)

## Intent

Agnes reads people from Okta, Google Workspace and Microsoft Entra twice today:

1. **Group sync** runs per person, on the request path (`schedule_if_stale` from `pat_resolver.py`), at most every 15 minutes. It already fetches the person's user record:
   - Okta `GET /api/v1/users/{id}` or the `profile.login` search;
   - Entra `/users/{id}`;
   - Google reads only `groups.list(userKey=…)`.

   It keeps only the id, login and status and throws the rest away.
2. **Directory sync** (the port, reshaped by W3) is a separate scheduled `directory-sweep` job with its own clients, token caches, credentials path (Google needs a stored key; keyless delegation does not work) and clock (`org_sources` rows `sync:<provider>`). It lists the whole company per provider and writes titles, managers, units, employee ids and departures.

The product owner decided on 18 Nov 2026 that this must be one sync: "it should be read within the normal sync we already have". One run per person reads groups and profile, and the company-wide pass lives in the same place, on the same credentials. They added one hard requirement: **it must be described well, including when a permission is missing somewhere.** An admin must never have to guess why titles or managers are empty.

## Goals

- **Per person.** Group sync keeps the profile it already receives and writes it to the directory in the same run:
  - Okta: no extra call.
  - Entra: the same `/users/{id}` call with a wider `$select` and `$expand=manager`, so usually no extra call.
  - Google: one extra `users.get` call.
- **Company-wide.** The pass that finds people who never signed in, renames and departures stays. It is moved into the group-source code: the same clients, the same token cache and the same credentials, including Google keyless domain-wide delegation. One scheduled job, one clock per provider.
- **Missing permissions are visible everywhere an admin looks, in plain words.** Each report says:
  - what still works;
  - what does not;
  - the exact permission;
  - where in the provider's console to grant it;
  - what to paste. For Google that is the client id and the full scope URL.
- The dead per-person directory code from the port is deleted:
  - `directory_sync/okta.py`, `entra.py` and `google.py` `read()`;
  - `OktaClient.get_profile`;
  - `GraphClient.get_org_profile`;
  - `directory_pg.record_sync_profile` and `mark_sync_stale`.

## Non-goals

- No new provider, no change to what a group membership grants, no change to SCIM or imports.
- No new rollout switch. Everything new runs only while `features.people` and `directory.sync.enabled` are on, which is the gate the directory sync already has.

## Anti-goals (failure even if it works)

- **Group sync gets slower, or fails, because of the profile part.** A refused or failed profile read never stops groups from syncing and never signs anyone out. It degrades only the directory part.
- **An instance with directory sync off makes any call it did not make before**, or sends a different request:
  - no wider `$select`;
  - no `$expand`;
  - no Google `users.get`;
  - no new token scope.
- **One missing permission floods the logs, the audit or the UI with one entry per person.** It is recorded once per provider and cleared on the next good read.

## Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Fold both parts into group sync. The per-person profile rides on the group fetch, and the company-wide pass becomes a group-source job on the same clients. | One clock and one set of credentials. Touches the group-sync path, so the "never break groups" rule must be enforced. | **Chosen** |
| B | Keep the separate directory sync, but share the clients and token caches. | Smaller change, but still two runs per person and two schedules. This is what the owner rejected. | Rejected |
| C | Per-person only, drop the company-wide pass. | Simplest, but people who never sign in and departures are never seen. W3 exists for exactly that. | Rejected |

## Design

### Per-person read

- **Carry the profile.** `FetchResult` (`app/auth/group_sources/types.py`) gets an optional `person: ListedUser | None` on `Groups` and `UserGone`. The `ListedUser` shape is the one the company-wide listing already produces.
- **Fill it** (only while directory sync is on):
  - **Okta:** keep the user object of `get_user` and of the login search instead of cutting it to id, login and status. Map it with `directory_sync/okta.py:listed_from`.
  - **Entra (app credentials):** use `get_listing_record`, the same URL with the listing's `$select` and `$expand=manager`. Map it with `listed_from(full=True)`.
  - **Entra (delegated sign-in token, `microsoft_group_sync.py`):** no profile. The company-wide pass covers those people.
  - **Google:** one `users.get(userKey=email, projection=full)` on the group-sync credentials.
- **Write it.** In `_fetch_and_apply` (`app/auth/group_resync.py`), after the groups are applied, a profile goes through the existing one-person write path (`apply_listed(source, [person])` + `finish_sweep(seen=None, header=False)`).
  - The write runs off the group-sync thread, because it takes the directory advisory lock.
  - An error there is recorded against the provider's directory state and never re-raised into group sync.
  - A per-person error does not move the company-wide clock (`due()` reads `last_error_at`).
- **Departures are not decided per person.** A `UserGone` from group sync writes nothing to the directory. Group sync returns it for an Okta suspended user (on leave in the directory), for a conflict (the login now belongs to another id) and for a failed login search (often a UPN or mail mismatch), and none of those is a departure. Departures stay with the company-wide pass, which reads the account status. *(Call made after the builder check.)*
- **One clock per person.** The group-sync claim is the only per-person clock; the directory side has none.

### Company-wide pass

- **Move the listing functions.** The Entra delta, the Okta `lastUpdated` search and the Google `users.list` plus `showDeleted` move next to their group sources. They use the group-source client factories and token caches.
- **Okta in group mode** (token scope `okta.groups.read`). The member listing `GET /groups/{id}/users` already returns full user profiles under that scope; `OktaMember` keeps them instead of cutting them to login, email and status. So members of mirrored groups get profiles without a new permission.
  - The company-wide listing still asks for `okta.users.read` on its own token request. Without the grant the request fails with `invalid_scope`, which is recorded as the missing permission `okta.users.read`.
  - The people part then reports `partial` ("people in the mirrored groups only"), not `missing_permission`.
  - Group sync keeps its own token unchanged. *(Call made after the builder check.)*
- **Google:** the listing uses the group-sync credential path, so keyless domain-wide delegation works. Without the user scope in the delegation, the token exchange fails with `unauthorized_client`, which maps to the missing `admin.directory.user.readonly`.
- **Keep the job.** The scheduled `directory-sweep` job stays as the one company-wide job, with its `org_sources` clock, cursor, `interval_minutes`, `departure_grace_days` and the empty-listing refusal. Only where it gets its clients changes. Its worker kind name may stay; the builder decides.
- **Address overrides.** `directory.sources.<provider>.base_url` and `login_url` (sovereign cloud, Okta custom domain, test double) stay, and they apply to the company-wide pass and photos.
  - While a provider has an override, the per-person capture is off for it, because the group fetch goes to another host. Its people part then comes from the company-wide pass alone.
  - Group sync and sign-in requests are unchanged. *(Call made after the builder check.)*
- **A race on the shared rows.** If a full listing marks a person deleted just after the per-person path wrote them, the next per-person write or listing restores them. The departure grace period means nobody drops out in between.

### Reporting a missing permission

Today the sync status has `scope: ok|missing|unknown`, `missing_scope` and a `hint`. Google has no hint at all, and the web says only "Grant X". The change:

- **One map per provider of what each permission enables** (`src/directory/sync.py`, next to `MISSING_SCOPE`). The map is used by REST, CLI, MCP, the web and the docs:

  | Provider | Permission | Where to grant it | Without it |
  |---|---|---|---|
  | Entra | `User.Read.All` (application) | App registrations → API permissions → Microsoft Graph → Application → User.Read.All → Grant admin consent | No titles, managers, units, people who never signed in, or departures |
  | Okta | `okta.users.read` | Applications → the Agnes app → Okta API Scopes → Grant | Same as Entra |
  | Google | `https://www.googleapis.com/auth/admin.directory.user.readonly` | Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope | Same as Entra |

  The Google row names the service account and, when a key is stored, its client id (`key["client_id"]`).
  - With keyless delegation no client id is known locally. The hint names the service-account email and says where its numeric client id is: Google Cloud console → IAM → Service accounts → the account → "OAuth 2 Client ID".
  - No new outbound call or IAM permission is added for it. *(Call made after the builder check.)*

- **Every surface says what works and what doesn't.**
  - The REST status (`GET /api/admin/directory/sync`) per provider separates `groups` (group sync health, read from the group source state) from `people` (the directory read).
  - Each part has `state`: `ok`, `partial` (Okta group mode without `okta.users.read`), `missing_permission`, `error`, `off` or `not_configured`.
  - An instance that has only Microsoft delegated sign-in, without Entra app credentials, gets people `not_configured` with the hint "add the Entra Group Source app credentials with User.Read.All"; the delegated token does not read profiles. *(Call made after the builder check.)*
  - Each part also carries `missing_permission`, `where_to_grant` and `without_it`, plus the provider's own words (`last_error_message`).
  - The same object feeds:
    - `agnes admin directory sync status`;
    - the MCP `admin_directory_sync_status`;
    - the web Sync tab;
    - the group-source admin page for that provider, which gets a "Directory" line: "Groups: syncing. People: Okta refused the read, grant okta.users.read in …".
- **Admin signal.** While any provider's people part is `missing_permission`, the existing Directory admin signal banner names it. It disappears after the next good read.
- **Recorded once.** A missing permission is stored once per provider (`record_sync_error` with `missing_scope`), not per person. It is audited once when it first appears and once when it clears, not on every attempt.
- **Docs in the same PR:**
  - `docs/auth-group-sources.md`: the permission table per provider lists group permissions and directory permissions side by side, with the "without it" column.
  - `app/user_docs/admin-directory.md`: "Setting up sync", one short numbered section per provider with the clicks above and what the Sync tab shows before and after.
  - `docs/CONFIGURATION.md`, `docs/api-reference.md`, the C4 model (the directory sync component merges into the group-sync one) and a changelog fragment.

### Surfaces that keep their shape

`POST /api/admin/directory/sync/run`, the CLI `sync run`, the MCP `admin_directory_sync_run` and the web "Sync now" button keep working. They now run the company-wide pass through the group-source clients. `email` still re-reads one person.

## Constraints

- **CLAUDE.md rules.** No comments in code. Route auth and audit posture unchanged. REST, CLI, MCP and docs in one PR. Glossary words: Group Source, Directory sync.
- **On-prem parity.** No new cloud dependency. The Google SDK is already approved for this port (18 Nov, #7678).
- **Tests.** The existing group-sync and directory-sweep tests must keep passing unchanged where behaviour is unchanged. New tests cover:
  1. Directory sync off: no extra request, byte-identical requests.
  2. A profile read failing on a missing permission while the groups still apply.
  3. One record per provider, not per person.
  4. Okta group mode with and without `okta.users.read`.
  5. Google keyless delegation listing.

## Left to the builder

- File layout of the moved listing functions.
- Whether `directory-sweep` keeps its worker kind name.
- The exact Pydantic field names under the `groups` / `people` split.
- How the group-source page renders its Directory line, inside the existing pattern archetypes.
