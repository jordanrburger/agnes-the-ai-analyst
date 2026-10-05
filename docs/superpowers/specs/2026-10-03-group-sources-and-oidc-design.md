# Group sources and generic OIDC sign-in — design

Status: proposal, version 5 (after review), 2026-10-03. Implementation plan for step 1: [2026-10-03-okta-group-source.md](../plans/2026-10-03-okta-group-source.md).

Agnes gets three directory adapters of the same shape (Google, Okta, Entra), one shared engine for refreshing groups, and one path for OIDC sign-in. Groups are read server-side by the user's stored ID, with no user tokens. Step one, Okta via its API, is enough for the first customer that needs it.

## What changed since version 4

| Area | Version 4 | Version 5 |
| --- | --- | --- |
| User refresh tokens | new table, rotation, locks | dropped; they come back once there is a concrete customer on Keycloak or Auth0 |
| Groups from Entra | the user's refresh token | app-only access to Graph, same registration as sign-in |
| Sign-in through Okta | a separate `oidc_userinfo` adapter | `okta_directory` keyed on the Okta ID from the token |
| Two Entra doors | `microsoft` next to `sso` | one implementation, `microsoft` is an alias |
| Shared refresh engine | only in step 4 | extracted right away in step 1 |
| DPoP in Okta | “maybe, not verified” | on by default; Agnes supports it |
| Matching in Okta | by email | by login; more than one hit means no binding |

The changes come from an internal review and from checks against the Okta and Microsoft documentation.

## Why

A customer on Okta has no way today to drive access in Agnes with its own groups. The concrete case is a customer whose groups live partly in Active Directory and partly in Okta, with almost none in Google.

| Provider | Sign-in | Groups | Refresh without a new sign-in |
| --- | --- | --- | --- |
| Google | yes | yes, via the Admin SDK | yes, every 15 minutes |
| Microsoft Entra (`microsoft` provider) | yes | yes, via the Graph API, off by default | no |
| External SSO (`sso` provider) | Entra only | no | no |
| Okta, Keycloak, Auth0 | no | no | no |

A session lasts 30 days. A group source without background refresh therefore keeps revoked access alive for up to a month.

## The proposal at a glance

```mermaid
flowchart TB
  idp0["Google Workspace<br/>groups not in token"] --> login0["Google login<br/>unchanged"] --> src0["google_directory<br/>Admin SDK<br/>service account"]
  idp1["Okta<br/>groups via the API"] --> login1["Google or OIDC<br/>okta preset"] --> src1["okta_directory<br/>Okta API<br/>service app"]
  idp2["Microsoft Entra<br/>groups via Graph"] --> login2["OIDC login<br/>entra preset"] --> src2["entra_directory<br/>Graph API<br/>app-only access"]
  idp3["Keycloak, Auth0<br/>groups in a claim"] --> login3["OIDC login<br/>generic settings"] --> src3["oidc_claim<br/>groups claim<br/>at sign-in only"]
  src0 --> common["Shared engine: 15-minute refresh and write<br/>extracted from today's Google refresh · rewrites only its own source<br/>nothing deleted on error · audit only on change"]
  src1 --> common
  src2 --> common
  src3 --> common
  common --> store["Group memberships<br/>each source rewrites only its own rows"]
  classDef changed stroke-width:3px
  class login1,login2,login3,src1,src2,src3 changed
```

Each column is one group source. Three read the provider's directory server-side and refresh every 15 minutes. The fourth takes groups from the token at sign-in only and is for providers we have no customer on yet.

## Layer 1: one path for OIDC sign-in

The `sso` provider becomes the only implementation of OIDC sign-in. Differences between providers are described by a preset, not by a separate branch of code.

| Preset | Stable user ID | Specifics |
| --- | --- | --- |
| `entra` | `oid` and `tid`; not `sub`, which in Entra differs per app registration | UPN as a fallback for email; refuses `common`, `organizations` and `consumers` |
| `okta` | `sub`, which is the Okta user ID | the 100-group limit on the claim |
| generic | `iss` and `sub` | none |

Today's env provider `microsoft` becomes an alias of the `entra` preset:

- The protocol and discovery are the same, and `sso.py` already imports helpers from `microsoft.py`.
- `microsoft` stores no ID, only an email. The `tid` and `oid` binding is therefore created by itself on the first sign-in.
- `microsoft_sync` rows and `entra:<id>` group keys stay.
- The `/auth/microsoft/callback` address stays as an alias, and the environment variables are adopted into the provider row.
- Behavior that changes: the mandatory domain list, forced SSO and account selection. Forced SSO becomes a per-provider switch and stays off after adoption.
- The on-prem documentation points customers at env `microsoft` with a restart today. That section is rewritten to `sso`, which also removes the restart.

Only DuckDB blocks deleting `microsoft.py` altogether, because `sso` is Postgres-only.

Unchanged: the allowed-domain list as the trust boundary, the admin test sign-in, and matching an existing account by email on first sign-in.

## Layer 2: group sources

One interface returns a user's groups, and each provider has its own adapter behind it. The interface has one operation: return the list of groups, or say “unavailable”. An empty list and unavailability are two different answers.

| Adapter | For | How it reads groups | User key | Status |
| --- | --- | --- | --- | --- |
| `okta_directory` | Okta | Okta API with a service app | Okta ID | new |
| `entra_directory` | Entra | Graph API with app-only access | `oid` | new; replaces the sign-in-only read |
| `google_directory` | Google Workspace | Admin SDK with a service account | email | exists, moves behind the interface |
| `oidc_claim` | Keycloak, Auth0 | `groups` claim in the token, at sign-in only | none | new |

The three directory adapters share one shape: server-side access, a query by the stored ID, a refresh every 15 minutes. None of them stores user tokens.

`oidc_claim` has no background refresh, so it keeps removed groups until the next sign-in, 30 days at most. A refresh-token path is added once there is a concrete customer on Keycloak or Auth0.

Two security rules:

- **Namespace.** Groups are stored as `okta:<id>`, `entra:<id>` and `oidc:<name>`. A group the provider names “Admin” can never collide with the system Admin group. Mapping to Admin is possible only through an explicit setting.
- **Account origin.** A source applies only to an account with a verified sign-in from an allowed domain, not to a password account. For Google this holds today only for the background refresh; `POST /auth/refresh-groups` skips the check, and a successful sync then marks the account as Google. The proposal closes that gap and does not copy it.

## The shared engine

The refresh engine is extracted from today's `group_resync.py` in step 1, and Okta is its first user. No second engine is built next to it.

What the engine already does and the adapters share:

- claiming a user so two processes never run the same refresh,
- the last-attempt clock in the database; `google_group_sync_state` today, keyed by user and source in the proposal,
- ordering snapshots by database time, so an older answer never overwrites a newer one,
- the account-origin check,
- an audit record only on change.

| The adapter's answer | What the engine does |
| --- | --- |
| a list of groups, even an empty one | the source's memberships are rewritten |
| unavailable | nothing changes, next attempt in 15 minutes |
| the user does not exist at the provider | the source's memberships are removed |

The Google Admin SDK cannot tell an empty list from an error. The Google adapter therefore reports an empty answer as “unavailable”, as it does today. The rule that an empty list rewrites memberships applies only to Okta and Entra; otherwise step 4 would change behavior.

A membership is keyed by user and group, without the source. When two sources map to the same group, a removal in one deletes it until the other refreshes. Thanks to the namespace this in practice concerns only the Admin group. The fix is among the open decisions.

## Okta: groups via the API

Agnes reads a user's groups from the Okta API with a service app, every 15 minutes. It works for people signed in with Google and with Okta alike, and it stores no user tokens.

| How the user signs in | How Agnes learns their Okta ID |
| --- | --- |
| through Okta (the `okta` preset) | straight from the token, the `sub` claim; nothing is matched |
| with Google | on the first refresh it looks the user up by Okta login; no hit or more than one hit means no binding |

1. Agnes asks Okta for a service-app token. It signs the request with its own key and attaches a DPoP header; the token is valid for an hour.
2. It calls `GET /api/v1/users/{id}/groups` with the stored Okta ID.
3. The groups pass the prefix filter and replace the memberships of the `okta_sync` source.

- **Login, not email.** Email is not unique in Okta; login is. The Okta login is matched against the email of the Agnes account.
- **DPoP.** Okta has it on by default for service apps. Agnes supports it, so IT does not have to turn anything off.
- **Identity conflict.** When the stored ID is gone and the same login has a different ID, memberships are removed and no new binding is made automatically. The admin sees the conflict in the panel.
- **Active Directory groups** should arrive in the same list when Okta imports them from AD. Not verified; it needs trying on a real instance.

## Entra: groups with app-only access

Agnes reads groups from Graph with app-only access, right after sign-in and then every 15 minutes. It uses the same app registration and the same secret it already holds for sign-in.

| Area | Today | New |
| --- | --- | --- |
| When groups are read | only at sign-in through `microsoft`; `sso` does not read them at all | after sign-in and then every 15 minutes, for all Entra accounts |
| With what | the user's token from sign-in | the application's token (client credentials) |
| Query | `/me/transitiveMemberOf` | `/users/{oid}/transitiveMemberOf` |
| Permission | delegated `GroupMember.Read.All` | application `User.Read.All` and `GroupMember.Read.All` |
| User key | email | `oid` from `user_external_identities` |

- **No new secret.** IT only adds the application permissions and grants admin consent.
- **Works without a new sign-in.** Where identities are already bound, the refresh starts right away.
- **No session without groups.** With a refresh token, a rejected token would leave the user signed in for 30 days with no groups and nothing prompting a new sign-in.
- **The permission is not broader.** Delegated `GroupMember.Read.All` reads the membership of all groups in an ordinary tenant just the same.
- **The sign-in scope widening goes away**, which needs a restart today.

The function for an application token already exists in the SharePoint connector (`get_app_token`), and its ACL mirror already requires application `GroupMember.Read.All`. `User.Read.All` alone is enough for the query, but Graph then returns only group IDs without names.

## Admin setup

The admin fills in three fields, sends IT a ready-made request and sees which groups Agnes found before turning it on. No secret is copied anywhere.

1. On `/admin/server-config`, open the Group sources panel and pick Okta.
2. Enter the Okta domain, for example `acme.okta.com`. Agnes generates a key and shows its public part.
3. Copy the request for IT with one button. It is four steps with the public key already filled in.
4. Get the client ID back from IT and paste it into the panel.
5. Press Test. Agnes asks Okta about the admin's own account and lists the groups it found.
6. Optionally set a group prefix, then enable the source.

What keeps the setup simple:

- **Three fields:** Okta domain, client ID and group prefix.
- **The key is created in Agnes.** The private part never leaves it; only the public part goes to Okta. The admin pastes or forwards nothing secret.
- **Test before enabling.** The source cannot be enabled until the test passes.
- **Errors say what to fix:** the `okta.users.read` permission is missing, the service app has no admin role, the login has more than one hit in Okta.
- **Status in the panel:** last successful refresh, number of users with groups from Okta, last error and identity conflicts.
- **The same from the CLI:** `agnes admin group-source okta set`, `test` and `enable`.

Entra is enabled in the same panel with one switch and a prefix. It needs no key and no new secret.

## User identity: an ID, not just an email

For every source Agnes stores the provider's stable user ID and queries by it from then on. Email is used for the first match at most.

| Path | First match | Stored today | Stored in the proposal |
| --- | --- | --- | --- |
| Okta, sign-in through Okta | not needed | the path does not exist | `sub`, which is the Okta ID |
| Okta, sign-in with Google | Okta login | the path does not exist | the Okta user ID |
| Entra through `sso` | email | `oid` and `tid` | unchanged |
| Entra through `microsoft` | email | nothing | `oid` and `tid`, on the first sign-in after the merge |
| Generic OIDC | email | the path does not exist | `iss` and `sub` |
| Google | email | nothing | `sub` from the token, in step 4 |

Why email is not enough:

- **Email recycling.** When an address is handed to someone else after a departure, Agnes would give the new person the old account and its groups.
- **Renames.** After an email change at the provider, a query by the old email would stop finding the user and the groups would disappear.

The `user_external_identities` table widens to one identity per provider. `sso_config` stays a single row for now, but the schema is prepared for several rows; Google and Microsoft would then be just presets. Google is not switched now.

## Google: tied to GCP

After this work Google will be the only group source that cannot be configured at runtime and does not work outside GCP. The proposal records that as a deliberate decision with a small fix for later.

- The read goes through a chain: the service-account email from the metadata server, GCP default credentials, an IAM signature, a token through domain-wide delegation, the Admin SDK.
- Outside GCE it stops at the metadata server and every refresh fails silently. An on-prem customer on Workspace gets sign-in but no groups, and the on-prem documentation says nothing about it.
- The subject, the service-account email, the prefix and the Admin mapping are all environment variables, so a change means touching the fleet and a restart.

The fix is not big: when the vault holds a service-account key, use it with the subject; otherwise keep today's keyless path. Subject and prefix become configuration keys. Nothing changes for the fleet.

## Configuration and secrets

An admin sets the new sources on a running instance, with no new environment variable, no Terraform and no restart.

| What | Where it lives | How it is set |
| --- | --- | --- |
| OIDC sign-in: issuer or tenant, client ID, preset, domains, enabled flag | `sso_config` row | `/admin/server-config`, `agnes admin sso set` |
| Client secret for sign-in and for Entra groups | `sso_config`, encrypted with the vault key | write-only endpoint, `agnes admin sso set-secret` |
| Okta group source: domain, client ID, prefix, enabled flag | instance configuration | Group sources panel, `agnes admin group-source okta set` |
| Private key for the Okta API | vault, encrypted | generated by Agnes; only the public part leaves |
| Identity bindings | `user_external_identities` table | written by sign-in and the first match; the admin can unlink a binding |
| Google sync | environment variables | unchanged, see the Google section |

- Configuration lives in three places today: environment variables, `sso_config` and the instance configuration. The proposal adds no fourth.
- The client secret sits in `sso_config`, not in the shared secret store `system_secrets`. Unifying that is out of scope.
- The schema changes only through an Alembic migration; the DuckDB backend does not get the new tables.
- On-prem: no cloud dependency. The new outbound destinations are the customer's Okta domain, the customer's issuer and Microsoft Graph.
- Writing secrets has no MCP tool, only REST and CLI.

## What the customer's IT sets up

Okta, reading groups through the API. Four steps; Agnes generates the request text, public key included:

1. In Applications, choose Create App Integration and the API Services type.
2. Under Client authentication, choose Public key / Private key and paste the public key from Agnes.
3. On the Okta API Scopes tab, grant `okta.users.read`.
4. On the Admin roles tab, assign the Read-only Administrator role and send the client ID to the Agnes admin.

This gives Agnes the right to read users and their groups across the whole Okta org. It cannot write anything.

Entra, groups. Two steps in the existing app registration:

1. Add the application permissions `User.Read.All` and `GroupMember.Read.All`.
2. Grant admin consent.

Sign-in through Okta, only if the customer wants it:

1. Create an OIDC app of type Web with the redirect URI `https://<agnes-host>/auth/sso/callback`.
2. Assign the app to the people or groups who should have access to Agnes.
3. Hand the Agnes admin the issuer URL, client ID, client secret and email domains.

The `groups` claim does not have to be turned on in Okta; `okta_directory` reads the groups.

## Delivery order

Step 1 is enough for the first customer.

| Step | Content | What it brings |
| --- | --- | --- |
| 1 | Extracting the shared engine from `group_resync.py`, the `okta_directory` adapter with DPoP and login matching, the Group sources panel and CLI | groups from Okta for people signed in with Google |
| 2 | One OIDC path with presets, `microsoft` as an alias, `oidc_claim`, rewritten on-prem documentation | sign-in through Okta, Keycloak and Auth0; one Entra door with no restart |
| 3 | The `entra_directory` adapter with app-only access | Entra groups fresh within 15 minutes for all Entra accounts |
| 4 | Google sync behind the interface as a wrapper around today's read; storing `sub` | one engine for all sources |

Refresh tokens come up only once there is a concrete customer on Keycloak or Auth0.

## Open decisions

Six things need deciding before the build. Each comes with a proposal.

| Question | Proposal | Alternative |
| --- | --- | --- |
| **Two sources, one group.** A removal in one source deletes a membership the other source also holds. In practice only Admin. | Check the other sources before removing. | Add the source to the membership key. |
| **Who gets groups from the Okta API** among accounts signed in with Google. | Only accounts from an allowed domain with a verified sign-in. | Every account with a matching login, password accounts included. |
| **Several identities per account.** Today a user has at most one external identity. | Widen to one identity per provider. | Keep the Okta ID only in the sync state. |
| **Google outside GCP.** It cannot be configured at runtime and does not work on-prem. | Record it as a known limitation and fix it after step 4. | Fix it already in step 4. |
| **SCIM.** It would replace the adapters for Okta and Entra and also handle account removal. Google does not offer it and it needs inbound connectivity. | Not now. | Build it instead of the Okta and Entra adapters. |
| **Number of OIDC providers.** Today `sso_config` is a single row. | Keep one, prepare the schema for several. | Several rows right away. |

## Not verified

- Whether the Okta API also returns a user's groups imported from Active Directory.
- Whether conditional access in Entra rejects refresh tokens often in practice. The proposal does not depend on it.
- Who in the fleet still uses env `microsoft`, and how many identities are bound through `sso`.

## Sources

Documentation pages opened:

- [Okta: Implement OAuth for Okta with a service app](https://developer.okta.com/docs/guides/implement-oauth-for-okta-serviceapp/main/): service app, own key, scopes, admin role
- [Okta: OpenID Connect & OAuth 2.0](https://developer.okta.com/docs/api/openapi/okta-oauth/guides/overview): the 100-group limit on the claim
- [Okta: Customize tokens with a groups claim](https://developer.okta.com/docs/guides/customize-tokens-groups-claim/main/): the `groups` claim
- [Microsoft Graph: List a user's memberships](https://learn.microsoft.com/en-us/graph/api/user-list-transitivememberof?view=graph-rest-1.0): application permissions for `transitiveMemberOf`
- [Microsoft: ID token claims reference](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference): the 200-group limit in the token, `sub` per registration

From search results only; I did not read these pages in full:

- [Okta: DPoP](https://developer.okta.com/docs/guides/dpop/nonoktaresourceserver/main/): DPoP is on by default for service apps
- [Okta Developer Community: sub claim](https://devforum.okta.com/t/why-is-the-sub-claim-in-the-access-token-and-id-token-different/3978): `sub` in the ID token is the Okta user ID
- [Okta: Okta Data Model](https://developer.okta.com/docs/concepts/okta-data-model/): login is unique, email is not
- [Okta: Standard administrator roles](https://help.okta.com/en-us/content/topics/security/administrators-admin-comparison.htm): the Read-only Administrator role
- [Okta API: List all groups](https://developer.okta.com/docs/api/openapi/okta-management/management/tags/userresources/other/listusergroups): a user's groups, the `okta.users.read` scope

Places in the Agnes code:

- [app/auth/providers/sso.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/app/auth/providers/sso.py) and [microsoft.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/app/auth/providers/microsoft.py): the two Entra doors
- [app/auth/group_resync.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/app/auth/group_resync.py): the refresh engine to extract
- [app/auth/group_sync.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/app/auth/group_sync.py): the Google read tied to GCP
- [connectors/sharepoint/graph_client.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/connectors/sharepoint/graph_client.py): `get_app_token`
- [app/auth/router.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/app/auth/router.py): `POST /auth/refresh-groups` without the origin check
- [src/models/sso.py](https://github.com/keboola/agnes-the-ai-analyst/blob/main/src/models/sso.py): `sso_config` and `user_external_identities`
