# External SSO sign-in (runtime-configured OIDC) — the `entra` preset: setup + trust model

The `sso` provider (`app/auth/providers/sso.py`) is an **optional, additional
login door backed by an OpenID Connect identity provider the customer owns**
— typically a customer whose users work in an instance the operator hosts.
Which provider it talks to is a **preset** on the config: `entra` (Microsoft
Entra ID, located by tenant ID — this page), `okta` (an Okta org, located by
its issuer URL — [`auth-sso-okta.md`](auth-sso-okta.md)) or `generic` (any
other OIDC issuer; same code path as `okta`). An existing config saved before
presets existed reads as `entra` and behaves exactly as before. Unlike the
env-var [`microsoft` provider](auth-microsoft-oauth.md) (the *operator's own*
tenant, configured at deploy time), everything here is configured by an admin
**at runtime** — web UI (`/admin/server-config` → *External SSO sign-in*) or
CLI (`agnes admin sso …`) — and read live from the database: enable, secret
rotation, tenant re-pointing and a preset change take effect on the next
login attempt, no restart.

On every external sign-in through the `entra` preset Agnes captures the
validated token's **`oid`** (directory object ID — the same ID Microsoft
Graph reports) and **`tid`** (tenant GUID) and stores them bound to the Agnes
user, so the rest of the application can resolve "which external principal is
this logged-in user" (`GET /api/me/external-identity`, the `agnes whoami`
*Linked identity* line, and the server-side repo lookup). Exactly **one**
external integration per instance; the `provider_type` discriminator
(`entra_oidc` here, `okta_oidc` / `generic_oidc` for the other presets) tells
the bindings apart.

The rest of this page is written for the `entra` preset. The trust model,
the lifecycle rules and the lockout protection hold for every preset; the
Okta page says where its claims differ.

**Requires the Postgres app-state backend.** On a DuckDB-backed instance the
admin API answers a typed `501 requires_postgres_backend` and the provider
simply reads as unavailable.

## Setup — what to exchange with the customer's IdP admin

**You (Agnes admin) → customer IdP admin** ("please register an app for us"):

```
App registration for Agnes single sign-on
=========================================
Platform:      Web
Redirect URI:  https://<agnes-host>/auth/sso/callback
Scopes:        openid email profile   (delegated, Microsoft Graph defaults)
               + GroupMember.Read.All (delegated, admin consent) only if
               this instance mirrors Entra groups — see "Entra group sync"
Claims:        no custom claim mapping needed — `oid` and `tid` arrive by
               default; make sure users have a usable email (email claim or
               mail-shaped UPN)
Assignment:    on the app's Enterprise Application, set Properties →
               "Assignment required?" to YES, then assign the intended
               users/groups. Without that setting Entra does NOT block
               unassigned users — any account in the tenant could
               authenticate (Agnes's domain allowlist still applies, but
               the tenant-side gate would be open)
Consent:       grant admin consent once for the organization (Enterprise
               applications → Permissions → "Grant admin consent for
               <tenant>"). Do this even though the scopes above are not
               admin-restricted: without the grant, first sign-in either
               shows every user a consent prompt (default policy) or
               fails outright (tenants that disable user consent), and
               Entra requires administrator consent regardless of policy
               once "Assignment required" is on — which the line above
               asks for. Application Administrator or Cloud Application
               Administrator suffices for these delegated scopes;
               Application Developer does not
```

**Customer IdP admin → you** (entered into the admin panel or `agnes admin sso set`):

- **Directory (tenant) ID** — GUID from the app registration's Overview page
  (a verified domain like `fabrikam.onmicrosoft.com` also works; the reserved
  multi-tenant endpoints `common` / `organizations` / `consumers` are refused,
  same validator as the `microsoft` provider).
- **Application (client) ID.**
- **Client secret value** + its expiry date (calendar the rotation — an
  expired secret surfaces as `/login?error=sso_oauth_failed` only).
- **The email domain(s) to permit** — the customer's own domains only. See
  the trust model below; this list is the whole game. The domain is taken
  from the identity Agnes *resolves* — the `email` claim when the token
  carries one, otherwise a mail-shaped `preferred_username`
  (`resolve_identity`, shared with the `microsoft` provider) — and that
  address need not sit on the organization's public domain: a tenant
  without a verified vanity domain typically asserts
  `<user>@<tenant>.onmicrosoft.com`. Deriving the list from the customer's
  website, or from the address you exchange mail with, fails closed as
  `domain_not_allowed`. The test sign-in in step 4 below prints the
  resolved identity, so run it before you settle the list.

## Configure, prove, enable

1. **Save the config** (disabled): tenant ID, client ID, provider name
   (the name only — the login page renders it as *Continue with {name}*),
   allowed email domains.
   ```bash
   agnes admin sso set --tenant-id <guid> --client-id <guid> \
       --display-name "Fabrikam" --domains "fabrikam.com"
   ```
2. **Store the client secret** (hidden prompt; encrypted at rest under
   `AGNES_VAULT_KEY`, never echoed back by any endpoint):
   ```bash
   agnes admin sso set-secret
   ```
3. **Probe the config server-side** — validates the tenant, checks the secret
   decrypts, and fetches the tenant's OIDC discovery document:
   ```bash
   agnes admin sso test
   ```
4. **Run the admin test sign-in** (web UI: *Test sign-in* on the SSO panel,
   i.e. `GET /auth/sso/login?mode=test`). This is an end-to-end proof against
   a tenant you cannot see into (redirect URI registered? secret valid?
   claims present?): admin-only, works **before** enabling and independent of
   `auth.providers`, completes the real code exchange, and renders the
   resolved email, `oid`, `tid`, the domain-allowlist verdict and which Agnes
   account the login *would* attach to — **without** creating a user, writing
   an identity, or issuing a session.
5. **Enable** — instantly reversible:
   ```bash
   agnes admin sso set --enable
   ```
   The button appears on the login page immediately — **unless the instance
   pins `auth.providers`**, in which case enabling changes nothing observable.

**Enabling does not add `sso` to `auth.providers`.** The login page, the
`/auth/sso/login` route and `sso_forced_for_email` all gate on
`provider_allowed("sso")`, so where `auth.providers` pins a list that omits
`sso` an enabled config is inert: no button renders, `/auth/sso/login` answers
404, and force-SSO never engages — the permitted domains quietly keep their
password and magic-link doors while `agnes admin sso status` reads ENABLED.
(Failing open is deliberate: forcing while the routes 404 would leave those
addresses with no door at all.) Add the provider on `/admin/server-config`, or:

```bash
agnes admin config apply <file> --confirm-danger
```

The overlay merge **replaces** the `auth` section rather than merging into it,
so the YAML must carry the whole section — `allowed_domain`, the `keboola` /
`microsoft` blocks and the rest — not just `providers`. Run `--dry-run` first:
it prints exactly which keys would be nulled.

`agnes admin sso status` shows the live state (config, secret presence, vault
key) at any point. An enabled config is announced in the boot log, naming the
trusted tenant and the permitted domains.

## Entra group sync (off by default)

With the `entra` preset, Agnes can mirror the signed-in user's Entra group
memberships into Agnes groups on every SSO sign-in, the same sync the
`microsoft` provider runs
([`auth-microsoft-oauth.md` → Entra group sync](auth-microsoft-oauth.md#entra-group-sync-off-by-default)):
a `GET /me/transitiveMemberOf/microsoft.graph.group` call (transitive, so
nested groups count) with the delegated access token from the sign-in, each
group kept as `entra:<object id>` (the key SharePoint ACL mirroring uses for
the same group), memberships written under `source='microsoft_sync'`. Admins
then grant resources to those groups instead of rebuilding every audience by
hand in `/admin/access`. The `okta` and `generic` presets never call Graph.

Turn it on:

1. **The customer's Entra admin** adds the delegated Microsoft Graph
   permission `GroupMember.Read.All` to the app registration (API
   permissions → Add a permission → Microsoft Graph → Delegated) and grants
   admin consent for the organization. Do this first: once Agnes asks for
   the permission, Entra refuses the sign-in of any user it has not been
   consented for.
2. **An Agnes admin** sets `auth.sso.group_sync_enabled: true` in
   `/admin/server-config`. It applies from the next sign-in, no restart:
   `/auth/sso/login` reads the switch per request and adds
   `GroupMember.Read.All` to the requested scope only while it is on.

This switch is separate from the `microsoft` provider's
`auth.microsoft.group_sync_enabled` on purpose. An instance that offers
both sign-ins usually points them at two organizations, and turning group
sync on for the operator's own tenant must not start asking the customer's
users for a permission their admin never granted.
`AGNES_MICROSOFT_GROUP_PREFIX` does not apply here, so this path never
refuses a sign-in over group membership; the domain allowlist and the
Enterprise Application's assignment stay the gates.

**Fail-soft.** A Graph error (permission missing, token without the scope,
outage) or an empty result leaves the user's existing `microsoft_sync`
memberships untouched and the sign-in proceeds. The admin test sign-in
(`?mode=test`) never requests the permission and never writes memberships.
The same rule means a user removed from every group in Entra, or a tenant
that revokes the consent, keeps the memberships Agnes last mirrored until an
admin removes them or group sync is turned off and the groups are cleaned up
in `/admin/access`.

A group this path sees is always kept under its own `entra:<object id>` key.
Unlike the `microsoft` provider, it never adopts a pre-2026-09
name-keyed group (`finance`, say) that the old Microsoft sync created: a
customer tenant controls its group names, and adopting the row would hand it
that group's grants.

Groups refresh at sign-in only. A change in Entra reaches Agnes at the
user's next SSO sign-in.

## BigQuery passthrough on an Entra sign-in instance

People can sign in to Agnes through Entra or Microsoft 365 and still read
BigQuery as themselves, but two Google pieces stay necessary, because
BigQuery checks permissions against Google identities, not Entra ones:

- **A Google OAuth client** (`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`)
  with the redirect URI `https://<agnes-host>/api/source-credentials/callback`
  and the scopes `openid`, `email` and `cloud-platform.read-only`. It does not
  have to be a login method: set the effective provider list explicitly
  (an unset one offers Google as soon as the client is configured) to the
  methods already offered, without `google`, for example `[sso]`
  (`[microsoft]` for the native provider), plus `password` only where it is
  already offered. With the Entra provider configured and enabled, the
  login page then shows Entra, **Use email and password** only with
  `password`, and no Google button. If `AGNES_AUTH_PROVIDERS` is set, it
  wins over `instance.yaml` and needs the same change, comma-separated
  (`AGNES_AUTH_PROVIDERS=sso`, or `microsoft` for the native provider, with
  `,password` appended where password is already offered).
- **A Google identity for every person who queries a passthrough table**,
  with a verified email
  equal to their Agnes email. The connect step refuses any other account with
  `identity_mismatch`. With an Internal consent screen they must be users of
  the Google organization that owns the OAuth client's Cloud project. For a
  company on Microsoft 365 the usual shape is Cloud Identity users there,
  federated with Entra, so the Google consent step reuses the Microsoft
  sign-in where the customer's sign-in policies allow it. Their BigQuery IAM is granted
  separately, on the data and billing projects.

After an Entra sign-in, Agnes sends a person with no active BigQuery
connection to Google's consent screen while any BigQuery connection or
table is passthrough; someone who declines is asked again at a later
sign-in, at most once every ten minutes in one browser session. The full checklist, including the IAM roles every
person needs, is in
[`DEPLOYMENT.md` → BigQuery passthrough](DEPLOYMENT.md#bigquery-passthrough-per-user-google-credentials)
and [`source-permissions.md`](source-permissions.md#turning-passthrough-on).

## Trust model — the domain allowlist is the boundary

**The external tenant's admin can assert any email.** Entra (like any IdP)
puts whatever email the tenant admin configures into the token. On a user's
first-ever SSO login Agnes attaches by email (the shared `ensure_user` path:
match case-insensitively, or JIT-create with `Everyone` membership only) — so
whoever controls the customer tenant can, for any email in the *permitted
domains*, attach to (or create) the matching Agnes account. Two layers keep
that contained:

- **Before an account links:** `allowed_email_domains` is **required and
  explicit** — it does *not* inherit the instance-level
  `auth.allowed_domain`, precisely so the customer tenant's assertion power
  never silently extends over operator accounts. List only domains the
  external tenant is entitled to assert (the customer's own domains, never
  yours). Empty list ⇒ the provider cannot be enabled, and the callback
  fails closed regardless. The check runs before any user is created.
- **After an account links:** the identity is pinned to the validated token's
  `(tid, oid)` pair. Subject binding beats email — an email change in the
  customer tenant cannot re-target the login onto a different existing Agnes
  account. When the token asserts a different email than the linked account
  holds, the account follows it (unless the `sso_email_follow` switch is
  turned off), but only when no other account holds the new address, neither
  the old nor the new address grants admin rights by address
  (`access.super_admins`, `SEED_ADMIN_EMAIL`), nothing is stored under the
  new address yet (no chat, upload, access list entry, workflow person or
  connection owner names it), and the account is a person.
  The rename runs right after the sign-in response: this sign-in completes
  under the old email, the person's running conversations are stopped, and
  the account carries the new email moments later. The database change
  commits first and the chat workspace folder moves right after it; if that
  move fails, the account keeps the new email, the unfinished move is
  recorded, and the person's next sign-in finishes it (so does repeating
  `agnes admin change-email <user id> <same address>`, which then only moves
  the files). If the rename itself fails, nothing changed and the next
  sign-in tries again. Otherwise the account keeps its email and the
  admin sees an `sso.identity.email_drift` audit row whose `reason`
  (`email_taken`, `address_has_references`, `privileged_address`,
  `not_a_person`, `invalid_email`, `other_email_sign_in`) says why; `email_taken` means a second
  account holds the address, and the fix is to merge it into this one;
  `address_has_references` means records already exist under the address,
  and an admin decides: `agnes admin change-email --dry-run` lists what the
  account would adopt, and the same command without `--dry-run` applies it. `other_email_sign_in` means the instance also offers Google,
  Microsoft or Keboola sign-in, which find the account by email: renaming it
  would send the next such sign-in under the old address to a new account,
  so an admin changes the email with `change-email` instead. With the
  `sso_email_follow` switch off the drift is only logged. The
  tenant is trusted: when a linked identity starts asserting an address no
  account holds yet (from an allowed domain), the account takes it, and the
  person who really owns that address is later refused with
  `sso_identity_conflict` at their first sign-in. Correct the address in the
  tenant and rename the account back (`agnes admin change-email`); do not
  unlink it, or the owner's next sign-in would attach to that account by
  email. Renaming back moves everything stored under the contested address
  to the old one, including anything created under it in the meantime. A
  *different* principal resolving to the same mailbox (canonically: email
  recycling after offboarding) is **refused** with `sso_identity_conflict`;
  the recovery is an explicit admin decision (`agnes admin sso unlink
  <user-id>`, or deactivate the old account).

**B2B guests** invited into the customer tenant authenticate too, and their
`email` claim carries their external address — tenant pinning does not stop
them; the domain allowlist does. The authorize redirect forces
`prompt=select_account` so a user holding several Entra sessions (or a guest
session) gets the account picker instead of a silent SSO into a
domain-allowlist refusal.

**Allowlisted domains are forced off the local credential doors.** While
the config is enabled (and `sso` is offered under `auth.providers`), the
password and magic-link doors — login, `/auth/token`, forgot-password,
invite and magic-link legs alike, including redemption of links minted
before the domain joined the allowlist — refuse every address whose domain
is in `allowed_email_domains`. This is what makes the delegation real: when
the customer tenant offboards someone, no previously set password or
bookmarked link keeps their Agnes access alive. Browser forms redirect such
addresses to `/auth/sso/login`; JSON credential endpoints answer their
usual generic refusal (no domain oracle). Existing password hashes are left
in place, just unusable — remove the domain from the allowlist (or disable
SSO) and those doors open again; nothing is destroyed. The scope is the
**local credential doors only**: the OAuth providers (google, microsoft,
keboola) are separate doors with their own domain policies, unchanged by
the forcing — if one of them is enabled and its policy admits an
allowlisted domain, it remains a way in, so keep those policies from
overlapping the SSO allowlist if the offboarding guarantee is to be
complete. Within its scope the external IdP's MFA/conditional-access
posture protects the only door these domains have.

Invitations follow the same rule: an invited address in an allowlisted domain
gets a sign-in link and no setup token, so the email never asks for a password.

**Accepted risks (v1), documented rather than mitigated:** first-login email
attach itself (same semantics as every Agnes provider); no session revocation
on unlink/disable (sessions are 30-day stateless JWTs — `users.active` is the
kill switch, as everywhere); and the operator trusts the customer tenant's
hygiene *within the permitted domains* (offboarding, guest curation). The
audit trail (`sso.identity.linked` rows, `email_at_link`, `last_login_at`)
is the detective control.

## Captured identities

- `GET /api/me/external-identity` — the caller's own linkage
  (`{linked, provider_type, tenant_id, subject, linked_at, last_login_at}`);
  also the *Linked identity* line on `/settings/profile` and in `agnes whoami`.
- `agnes admin sso identities [--limit --offset --json]` — all linked
  identities, newest first, paginated.
- `agnes admin sso unlink <user-id>` — hard-deletes one binding (the
  mis-attach recovery tool). The user row is untouched; their next SSO
  sign-in re-attaches by email.
- Deliberately **no JWT claim** carries the external identity: a claim would
  snapshot link state into a 30-day token with no kill switch. Server-side
  consumers resolve it live via
  `user_external_identities_repo().get_by_user_id(user_id)`.

## Lifecycle & lockout protection

- **Disable / clear-secret / delete-config are last-login-door guarded**:
  each answers `422 last_login_door` when the operation would leave the
  instance with **no usable sign-in method** (e.g. `auth.providers: [sso]`
  with no user holding a password). Open another door first — set a password
  for an admin, or widen `auth.providers`. Break-glass with server access:
  the `AGNES_AUTH_PROVIDERS` env override (env wins over instance.yaml) plus
  the registry's password/email rescue.
- **Domain forcing follows the live config** — it applies exactly while the
  provider is enabled, complete and offered, with no persistent state of its
  own. Each of the guarded operations above also lifts the forcing, which is
  why a password holder inside a forced domain still satisfies the guard:
  their password door is the one that reopens the moment the operation
  lands.
- **Deleting the config keeps the identity rows** — they are historically
  true links, inert unless the same tenant is configured again, purgeable
  per-user via `unlink`.
- **Re-pointing at a different tenant** needs no cleanup: stale bindings are
  unreachable by the login lookup and self-heal (are replaced, loudly
  logged) on each user's next successful sign-in through the active config.
- A secret that no longer decrypts (rotated/malformed `AGNES_VAULT_KEY`)
  reads as *unset*: the provider turns unavailable and the boot log carries a
  loud error — it never 500s.

## `/login?error=…` codes this provider emits

| Code | Meaning |
|---|---|
| `sso_not_configured` | Provider not configured/complete (or the secret no longer decrypts). |
| `sso_oauth_failed` | The OAuth exchange failed (expired secret, misregistered redirect URI, Entra-side error). Details are in the server log, `repr()`-escaped. |
| `sso_no_email` | The token carried neither an `email` claim nor a mail-shaped UPN (B2B guest `#EXT#` UPNs are refused as identities). |
| `sso_no_subject` | The token carried no `oid` claim (the `sub` claim is deliberately never used — it is pairwise per app registration). |
| `sso_wrong_tenant` | The token's `tid` does not match the configured tenant GUID (belt-and-braces on top of the tenant-pinned issuer validation). |
| `domain_not_allowed` | The resolved email's domain is not in `allowed_email_domains` (shared copy with the other providers). |
| `sso_identity_conflict` | A different external principal already resolves to this mailbox's account, or vice versa — an admin must unlink or deactivate. |
| `deactivated` | The bound Agnes account is deactivated. |

## Common failure modes

- **Button missing from the login page** → `agnes admin sso status`: the
  provider renders only when configured + secret decryptable + enabled +
  (`auth.providers` unset or naming `sso`) + Postgres backend. When
  `auth.providers` is the missing leg, `GET /auth/sso/login` answers 404 and
  force-SSO is inactive too, while status still reads ENABLED — see *Configure,
  prove, enable*.
- **Every sign-in dies on `domain_not_allowed`** → the user picked (or Entra
  silently reused) an account outside the permitted domains — the account
  picker is forced, so re-try and pick the right one; or the allowlist is
  missing the customer domain.
- **Every sign-in fails right after turning on Entra group sync** → the
  customer tenant has not granted admin consent for `GroupMember.Read.All`
  (Entra answers the authorize request with a consent error, surfaced as
  `sso_oauth_failed`). Turn `auth.sso.group_sync_enabled` off to restore
  sign-in at once, then ask the customer's admin to grant consent.
- **Groups from Entra never appear** → group sync is off, the preset is not
  `entra`, or Graph refused the token (the server log carries
  `Microsoft Graph group fetch failed`); existing memberships stay as they
  were.
- **`sso_oauth_failed` right after it worked yesterday** → the customer's
  client secret expired; ask for a new value and `agnes admin sso set-secret`.
- **Unassigned customer users can start a sign-in** → the customer forgot
  *Assignment required = Yes* on their Enterprise Application (see the
  checklist); Agnes's allowlist still refuses foreign domains, but the
  tenant-side gate should be closed too.
- **A permitted-domain user reports password login / forgot-password
  bouncing them to the SSO sign-in** → working as designed: their domain is
  in `allowed_email_domains`, so the SSO door is the only one that opens
  (see the trust model). If that user genuinely should not be federated,
  their domain does not belong on the allowlist.
