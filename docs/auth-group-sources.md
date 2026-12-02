# Group sources: Okta, Microsoft Entra ID and Google Workspace

Agnes can read each user's groups from a directory's API with an app
credential and mirror them as groups in Agnes, independently of how the user
signs in. This page covers Okta and, further down,
[Microsoft Entra ID](#microsoft-entra-id) and
[Google Workspace](#google-workspace). [`auth-groups.md`](auth-groups.md)
covers how Google groups are stored and refreshed.

## What it does

Agnes reads a user's Okta groups with a service app, at most every 15 minutes
per active user, and mirrors them as read-only groups. Sign-in is unchanged:
people keep signing in the way they do today, and Okta is only asked which
groups they belong to. The source needs the Postgres app-state backend; on the
DuckDB backend its endpoints answer `501 requires_postgres_backend`.

The source only reads. It never changes anything in Okta.

## Set it up

The admin fills in three fields, sends the Okta admin a ready-made request,
and sees which groups Agnes found before turning the source on. No secret is
copied anywhere. The domain is saved first and the client ID later, once the
Okta admin sends it back; the source cannot be turned on until both are set.

| Step | Panel (`/admin/server-config`, Group sources) | CLI |
|---|---|---|
| 1. Enter the Okta domain (for example `acme.okta.com`) and save | Okta domain, then **Save** | `agnes admin group-source okta set --domain acme.okta.com` |
| 2. Generate the signing key; Agnes keeps the private part and shows the public part | **Generate key** | `agnes admin group-source okta new-key` |
| 3. Send the request to the Okta admin | **Copy request for IT** | the request is printed by `new-key` |
| 4. Paste the client ID the Okta admin sends back | Client ID, then **Save** | `agnes admin group-source okta set --client-id <id>` |
| 5. Test: Agnes looks up your own account in Okta and lists the groups it found | **Test** | `agnes admin group-source okta test` (`--login` for another login) |
| 6. Optionally set a group prefix, then turn the source on | Group prefix, **Save**, then **Turn on** | `agnes admin group-source okta set --group-prefix <prefix>`, then `agnes admin group-source okta enable` |
| 7. Optionally let one Okta group confer the Admin role, see [Admin from a directory group](#admin-from-a-directory-group) | Admin group, then **Save** | `agnes admin group-source okta set --admin-group <group id>` |

Turning the source on runs the test for your own login again and enables the
source only if it passes. The signing key is stored encrypted in the vault, so
the server needs `AGNES_VAULT_KEY` before **Generate key** works. A group
prefix limits which Okta groups are mirrored; leave it empty to mirror all of
them (built-in groups excepted, see below).

Other commands: `agnes admin group-source okta status`, `disable`, `bindings`
and `unlink`.

Groups from Okta are keyed `okta:<id>` in Agnes (the display label is the Okta group name). A table access policy that compares `$user_groups` must use that key, for example `list_contains($user_groups, 'okta:00g1abc')`; a literal that matches no group key gives that audience no rows, and Admin → Tables warns about it.

## Reading per group instead of per user

Some Okta admins will not grant `okta.users.read`. They grant `okta.groups.read`,
limited to groups named by a convention such as `grp_<product>_<role>`; any other
group answers `403`. For that, set the membership mode to `group`
(`agnes admin group-source okta set --membership-mode group`, or the panel's
**Read memberships** field) and set the group prefix to the convention, for
example `grp_foundryai_`.

- Agnes lists the groups with `GET /api/v1/groups?search=profile.name sw "<prefix>"`,
  then pages each group's members with `GET /api/v1/groups/{id}/users`.
  Discovery repeats on every refresh (every 15 minutes while someone is active),
  so a group the Okta admin creates later appears without any change in Agnes.
- With the `okta_groups_upfront` switch on (the default), every discovered group is also
  created in Agnes right after the listing, with no members yet, so access can be
  granted to it before any of its members signs in. The listing runs during the
  group sync of any signed-in person, not only a member, at most every 15 minutes
  per process. Existing groups are left as they are and nothing is deleted. With
  the switch off a group appears only when its first member is synced, so an
  instance few people use (a dev instance) lacks the groups nobody there belongs to.
- Discovery needs a prefix: it never lists every group. With an empty prefix only
  the fallback group IDs are read, with no listing call. A prefix with a quote,
  backslash or control character is refused when saved (`422`) and answers
  `unavailable:bad_prefix` if it is already stored. Discovered groups are
  filtered by the prefix again on the Agnes side, and built-in groups are dropped.
  A listing that finds nothing is `unavailable:no_groups_found`, never an empty
  result that would clear memberships.
- The first time an account's email matches an Okta member, Agnes records that
  Okta user ID for the account (the same binding as per-user mode, including
  `bindings` and `unlink`). From then on the account's groups are those the bound
  Okta user is a member of, so a renamed email keeps working and an email that is
  reassigned to another person in Okta does not pass the former owner's groups to
  the account's new owner: when the bound user is in no group and another Okta
  user holds the email, the account is a `conflict` and its Okta groups are
  cleared until an admin unlinks it. An Okta user already bound to another
  account is `unavailable:binding_conflict`; two Okta users with one email are
  `unavailable:ambiguous_login`.
- Okta lists suspended and deactivated users (`SUSPENDED`, `DEPROVISIONED`)
  among a group's members. Agnes skips them, the same two statuses per-user
  mode treats as gone: an account bound to such a user is `user_gone` and
  loses every Okta group, including the groups Okta refused on that refresh;
  an account never binds to such a user; and the member counts **Test**
  reports leave them out. Reactivating the user in Okta restores the groups
  at the next refresh. When a group read fails and its last snapshot
  disagrees with another group's, the most recent successful read decides
  the user's status.
- Group IDs (`--groups 00g1abc,00g2def`) are a fallback, used when Okta refuses to
  list groups, and the only source when the prefix is empty. The group name is
  fetched with `GET /api/v1/groups/{id}`, and the ID is shown when that is
  refused too.
- A group Okta refuses (`403`) or no longer finds (`404`) is reported by **Test**
  with its error and is left out of the refresh; it does not stop the others.
  Nobody is added to it, and a membership an account already holds from it is
  kept, not removed, because Agnes cannot tell whether the person left. A
  transient failure (timeout, `5xx`, rate limit) on a group read before keeps its
  last known members. **Test** also says whether the groups came from discovery
  or from the fallback, and whether listing was refused. A failed discovery is
  not retried for every request; it waits a minute.
- Okta's group search matches the beginning of the name.

Changing the mode, or the group IDs, turns the source off like changing the
client ID does. The Okta admin request then asks for `okta.groups.read` only.

## What the Okta admin does

The request from step 3 contains these steps with the public key filled in:

1. Create an app integration of type API Services.
2. Under client authentication choose Public key / Private key, add a key and
   paste the public key from the request.
3. On the Okta API Scopes tab grant `okta.users.read`.
4. On the Admin roles tab assign Read-only Administrator, then send back the
   client ID.

DPoP may stay on; Agnes supports it. The app needs only `okta.users.read` and
the Read-only Administrator role, nothing wider.

## Who gets groups

Only accounts with a verified sign-in: Google, or external SSO. Password and
magic-link accounts never get Okta groups, because Agnes has no proof that the
person controls that email address at the directory.

Agnes started recording Google sign-ins when this source shipped. An account
whose last Google sign-in is older than that, and that holds no Google group,
is not eligible yet; it becomes eligible at its next Google sign-in. The
background refresh records such accounts as `not_eligible`, and the panel and
`agnes admin group-source okta status` show how many there are.

The Okta login must equal the account's email, compared case-insensitively. An
account whose Okta login is something else (a short username, an alias) gets
no groups: the background refresh records `user_gone`, and **Test**, `test`
and **Turn on** show `user_not_found`.

## How a user is identified

Agnes matches an account to an Okta user by login the first time, then stores
the Okta user ID and queries by that ID from then on. A renamed email or a
recycled address therefore does not hand one person's groups to another.

A conflict is an account whose stored Okta user no longer exists, while
another Okta user now has the account's email as login. Agnes keeps the old
binding, clears the account's Okta groups and records `conflict`; it does not
re-bind on its own. An admin reviews the account (`agnes admin group-source
okta bindings --conflicts`, or the conflict list in the panel) and unlinks it
(**Unlink**, or `agnes admin group-source okta unlink <user_id>`). Unlinking
forgets the binding and removes the account's Okta memberships; the next
refresh matches by login again.

## Group names

Each Okta group becomes a group with the key `okta:<id>` and the Okta name as
its description. Everywhere Agnes names a group to a person (pages, dialogs,
notifications, admin views) it shows the Okta name with the group prefix left
off, as it does for Google groups. The key is what grants, access policies and
settings store, so it does not change when the group is renamed in Okta, and
the CLI and MCP tools accept either the name or the key. Groups from
Okta are read-only in `/admin/access`, and search finds them by key or by name.

- Built-in Okta groups (type `BUILT_IN`, such as the all-users group) are
  skipped.
- With a group prefix set, only groups whose name starts with it (ignoring
  case) are mirrored.
- An Okta group never maps to Everyone, and it maps to Admin only through the
  one explicit setting in
  [Admin from a directory group](#admin-from-a-directory-group). Keys are
  always `okta:<id>`, so an Okta group called "Admin" is just another group.
- If a group with that key already exists but was not created by this source,
  it is skipped.

Whether the Okta API returns groups imported from Active Directory has not
been verified. Run **Test** with a user who is in such a group and check that
it is listed before relying on it.

## Outcomes

The panel and `agnes admin group-source okta status` show the outcome of the
last refresh. A failure is recorded as `unavailable:<code>`; the previous
memberships stay in place until a refresh succeeds. "Last failure" reports
only failures of the source itself; `ambiguous_login` and `binding_conflict`
concern one account each and are counted separately, and accounts with
`binding_conflict` are listed with the conflicts.

| Outcome | Meaning | Fix |
|---|---|---|
| `applied` | The groups were read and mirrored. | None. |
| `user_gone` | No Okta user has the account's email as login, or the bound Okta user no longer exists or is suspended or deprovisioned. Okta memberships are removed. | Reactivate the user in Okta, or make the Okta login equal the account email. |
| `not_eligible` | The account has no Google or external SSO sign-in that Agnes recorded (a password or magic-link account, or a Google account not signed in since this source shipped), so its Okta groups are not read. | Sign in with Google or external SSO. |
| `conflict` | The stored Okta user is gone and another Okta user has this login. Groups are cleared. | Unlink the account, see above. |
| `unavailable:not_configured` | Domain, client ID or key is missing. | Enter the Okta domain and client ID, and generate a key first. |
| `unavailable:client_rejected` | Okta rejected the client. | Check the client ID and that the public key shown in Agnes is the one saved on the Okta app. |
| `unavailable:scope_not_granted` | The app lacks the scope. | Grant `okta.users.read` on the app's Okta API Scopes tab. |
| `unavailable:role_missing` | The app has no admin role, or the app sees no users at all (Okta returns an empty list when the app has no admin role). | Assign Read-only Administrator on the app's Admin roles tab. |
| `unavailable:dpop_rejected` | Okta rejected the proof-of-possession header. | Check the server clock. |
| `unavailable:unauthorized` | Okta rejected the request. | Check the client ID and the public key. |
| `unavailable:rate_limited` | Okta is rate limiting requests. | Try again in a minute. |
| `unavailable:server_error` | Okta answered with a server error. | Try again later. |
| `unavailable:network` | The Okta domain could not be reached from the server. | Check egress to the Okta domain. |
| `unavailable:bad_response` | Okta answered in an unexpected format. | Check the domain really is an Okta org. |
| `unavailable:too_many_groups` | The user is in more groups than can be read. | Remove the user from some groups in Okta. The Agnes group prefix does not help: it is applied after every group is read. |
| `unavailable:user_not_found` | No Okta user has this login. Shown only by **Test**, `test` and **Turn on**; the background refresh records `user_gone`. | The Okta login must equal the account's email. |
| `unavailable:ambiguous_login` | More than one Okta user has this login. | Remove the duplicate in Okta. |
| `unavailable:group_listing_forbidden` | Group mode only: Okta refused to list groups and no group IDs are set. | Allow `okta.groups.read` for the app, or enter group IDs. |
| `unavailable:group_forbidden` | Group mode only: Okta refused to list one group's members. | Add the group to the app's allowed groups. |
| `unavailable:bad_prefix` | Group mode only: the group prefix is empty or has a quote, backslash or control character. | Fix the prefix, or use group IDs. |
| `unavailable:no_groups_found` | Group mode only: no group matched the prefix and no group IDs are set. | Check the prefix. |
| `unavailable:binding_conflict` | Another account is already bound to this Okta user. | Unlink the other account. |

## Turning it off

**Turn off** (`agnes admin group-source okta disable`) removes every
membership that came from Okta, the Admin role mapped by the admin group
included, and works even when the source is already off.
The groups themselves and the grants given to them stay, so nothing needs to
be granted again. Turning the source on again restores memberships within 15
minutes of each user's next request.

## Rotating the key and changing the domain

Generating a new key turns the source off, and so does changing the domain or
the client ID. The source stays off until the next passing test and **Turn
on**. Nothing is deleted meanwhile: memberships, groups and bindings stay as
they were, and since nothing refreshes them, the panel and `status` show how
many Okta memberships remain while the source is off. **Turn off** removes
them.

The generic server configuration editor cannot change the Okta source. It
accepts the `group_sources` section only with the values already stored; any
other value is refused with `422`. Use the Group sources panel or `agnes admin
group-source okta`.

## Limits

- About one token request an hour, and per active user every 15 minutes one
  Okta user lookup plus one group listing request per 200 groups.
- At most 10,000 groups per user; beyond that the outcome is
  `unavailable:too_many_groups`.
- `POST /auth/refresh-groups` is a Google operation. On the Postgres backend
  it answers `409 not_google_account` for an account without a Google origin.
- **Test** and **Turn on** each allow 20 requests per hour per client IP;
  the two limits are counted separately.

## Microsoft Entra ID

The Entra group source reads each user's transitive Entra groups through
Microsoft Graph with an app registration's client credentials, at most every
15 minutes per active user, whatever door the person signs in through:
the built-in `microsoft` provider, the runtime `sso` provider's Entra preset,
or Google. It exists because the sign-in-time sync in
[`auth-microsoft-oauth.md`](auth-microsoft-oauth.md#entra-group-sync-off-by-default)
reaches Agnes only at sign-in: a person moved out of an Entra group kept the
Agnes group, every grant on it and every `$user_groups` policy, until their
next sign-in, and a long-lived session or PAT held it for weeks.

### One truth, one writer sentinel

The source writes the **same rows the sign-in sync writes**: memberships with
`source='microsoft_sync'`, groups keyed `entra:<object id>`, created by
`system:microsoft-sync`. A refresh replaces the user's whole `microsoft_sync`
set, so a membership a Microsoft sign-in wrote is removed by the next
background refresh that no longer sees it, within 15 minutes. A separate
source name would have left the sign-in rows standing after the directory
said the group was gone, which is the problem this source exists to close.
The SharePoint ACL mirror keys the same Entra groups identically
(`src/entra_identity.py`), so all three writers converge on one row per
group; a group row the sign-in sync or the ACL mirror created is adopted,
never duplicated, and a row with that key created by anyone else is skipped.

### Set it up

The admin enters the tenant and client IDs, stores the client secret, and
sees which groups Agnes found before turning the source on. The source needs
the Postgres app-state backend; on the DuckDB backend its endpoints answer
`501 requires_postgres_backend`.

| Step | Panel (`/admin/server-config`, Group sync card) | CLI |
|---|---|---|
| 1. Ask the Entra admin for an app registration (request text below) | **Copy request for your Entra admin** | `agnes admin group-source entra request` |
| 2. Enter the directory (tenant) ID and the application (client) ID | Tenant ID and Client ID, then **Save** | `agnes admin group-source entra set --tenant-id <guid> --client-id <guid>` |
| 3. Store the client secret | Client secret | `agnes admin group-source entra set-secret` (hidden prompt) |
| 4. Test: Agnes looks up your own address and lists the groups it found | **Test with my login** | `agnes admin group-source entra test` (`--login` for another address) |
| 5. Optionally set a group prefix, then turn the source on | Group name prefix, **Save**, then **Switch group sync on** | `agnes admin group-source entra set --group-prefix <prefix>`, then `agnes admin group-source entra enable` |
| 6. Optionally let one Entra group confer the Admin role, see [Admin from a directory group](#admin-from-a-directory-group) | Admin group, then **Save** | `agnes admin group-source entra set --admin-group <group object id>` |

Both IDs are GUIDs as shown on the app registration's Overview page; a
verified domain is not accepted for the tenant, because the binding below
compares the tenant ID a sign-in token carries (`tid`) with the configured
one. The client secret is stored encrypted in the vault, so the server needs
`AGNES_VAULT_KEY` before it can be saved; it is never returned by any
endpoint. Rotating it does not turn the source off (the new secret is already
valid at Entra); removing it does. Changing the tenant or client ID turns the
source off until the next passing test; nothing is removed meanwhile, so
memberships read from the previous tenant stand until **Switch off** removes
them (accounts bound to the previous tenant are then `other_tenant` and
untouched until an admin unlinks them or the source is turned off).

Other commands: `agnes admin group-source entra status`, `disable`,
`clear-secret`, `bindings` and `unlink`.

### What the Entra admin does

1. Entra admin center → **App registrations** → **New registration** (any
   name, no redirect URI; this app never signs anyone in).
2. **Certificates & secrets** → create a client secret; send it back together
   with the **Directory (tenant) ID** and **Application (client) ID** from the
   Overview page.
3. **API permissions** → **Add a permission** → **Microsoft Graph** →
   **Application permissions** → `User.Read.All` and `GroupMember.Read.All`.
4. **Grant admin consent** for the tenant on the same page.

`User.Read.All` is what lets the app look a user up by address and read
`accountEnabled`; `GroupMember.Read.All` is what
`GET /users/{id}/transitiveMemberOf` needs. Graph's documented alternatives
(`Group.Read.All`, `Directory.Read.All`) are wider and work too. Without
admin consent every call answers `403` and the outcome is
`unavailable:permission_missing`.

### Who gets groups, and how a user is identified

Only accounts Agnes has some proof for: a recorded Microsoft sign-in (the
built-in provider now records the token's `oid`/`tid` for the account on
every sign-in), an external SSO identity, a Google sign-in, or memberships
the Microsoft sign-in sync already wrote. Password and magic-link accounts
with none of those are recorded as `not_eligible`. An account whose last
Microsoft sign-in predates this source and that holds no Entra group becomes
eligible at its next sign-in.

Agnes binds an account to one Entra user and then queries by object ID:

- a Microsoft sign-in binds the token's own `oid` (strongest, no lookup);
- an `sso` Entra identity in the same tenant binds its subject;
- otherwise the first refresh looks the account's email up as
  `userPrincipalName` or `mail` (case-insensitive) — zero hits is
  `user_gone`, two or more is `unavailable:ambiguous_login`.

From then on a renamed address keeps working and a recycled address does not
hand one person's groups to another: a bound Entra user that no longer exists
while another Entra user now holds the address is a `conflict`, its groups are
cleared, and an admin reviews it (`bindings --conflicts`) and unlinks it.

A person whose Microsoft or SSO sign-in is through a **different tenant** than
the configured one is left alone: the refresh records `other_tenant` and
touches nothing, so the groups their sign-in mirrors stand instead of two
tenants overwriting each other every 15 minutes. The sign-in path mirrors
the tenant the person actually uses; point the source at that tenant.
Group names: each group becomes `entra:<object id>` with
`Mirrored from Microsoft Entra group <mail or display name> (<id>)` as its
description, read-only in `/admin/access`. The prefix, when set, matches the
group's `mail` or, failing that, its `displayName`, case-insensitively — the
same rule as `AGNES_MICROSOFT_GROUP_PREFIX`. People see the group by that
mail (without its domain) or display name, with the source's group prefix
left off, as for Google and Okta groups; the key stays `entra:<object id>`.

### Outcomes

| Outcome | Meaning | Fix |
|---|---|---|
| `applied` | The groups were read and mirrored. | None. |
| `user_gone` | No Entra user has the address, or the bound account is deleted or `accountEnabled` is false. Entra memberships are removed. | Re-enable the user in Entra, or make the address match. |
| `not_eligible` | No Microsoft, SSO or Google sign-in is recorded for the account and it holds no Entra group. | Sign in through the identity provider once. |
| `conflict` | The bound Entra user is gone and another Entra user has this address. Groups are cleared. | Unlink the account. |
| `other_tenant` | The account signs in through another Entra tenant; its groups are left to the sign-in sync. | Configure the source for the tenant people sign in with. |
| `unavailable:not_configured` | Tenant ID, client ID or client secret is missing. | Enter them, store the secret. |
| `unavailable:client_rejected` / `client_not_found` / `tenant_not_found` | Entra did not issue a token for these IDs and this secret. | Check the IDs and the secret against the app registration. |
| `unavailable:secret_expired` | The client secret has expired. | Create a new one on the app registration and store it. |
| `unavailable:permission_missing` | Graph answered `403`. | Grant the two application permissions and admin consent. |
| `unavailable:unauthorized` | Graph rejected the token. | Check the client ID and the secret. |
| `unavailable:rate_limited` / `server_error` / `network` / `bad_response` | Graph could not be used right now. Memberships stay. | Retry later; check egress to `graph.microsoft.com` and `login.microsoftonline.com`. |
| `unavailable:too_many_groups` | More than 50 pages of 999 groups. | Remove the user from some groups. |
| `unavailable:ambiguous_login` | More than one Entra user has the address. | Remove the duplicate in Entra. |
| `unavailable:binding_conflict` | Another account is already bound to this Entra user. | Unlink the other account. |

### Turning it off

**Switch group sync off** (`agnes admin group-source entra disable`) removes
every `microsoft_sync` membership — including those a Microsoft sign-in
wrote, since they are the same rows, and the Admin role mapped by the admin
group — while groups and their grants stay. The
sign-in sync, if enabled, writes them again at each person's next sign-in,
and turning the source back on restores them within 15 minutes of each
user's next request.

### Limits

- One token request an hour, and per active user every 15 minutes one user
  lookup plus one group listing request per 999 groups.
- Global Microsoft cloud only (`graph.microsoft.com`); national clouds are not
  supported.
- **Test** and **Switch on** each allow 20 requests per hour per client IP.

## Google Workspace

The Google group source reads each user's Workspace groups through the Admin
SDK Directory API with domain-wide delegation. Without it, Google groups are
read at sign-in and refreshed in the background at most every 15 minutes per
active user; how that works, how groups are stored and how the prefix sign-in
gate behaves is in [`auth-groups.md`](auth-groups.md). This section covers
what the admin-managed source adds.

The managed source is behind the rollout switch `google_group_source`, which
is off by default. With the switch off nothing changes: Google group sync is
configured by environment variables only, the admin routes below answer as
other switched-off routes do, the card is hidden and `group_sources.google`
in `instance.yaml` is ignored. Turn the switch on at `/admin/server-config`
(Feature switches).

### Two modes

| | Environment mode | Managed mode |
|---|---|---|
| Used when | The switch is off, or it is on and the admin has not turned the source on | The switch is on and an admin turned the source on |
| Settings come from | `GOOGLE_ADMIN_SDK_SUBJECT`, `GOOGLE_ADMIN_SDK_SA_EMAIL`, `AGNES_GOOGLE_GROUP_PREFIX`, `AGNES_GROUP_ADMIN_EMAIL` | `group_sources.google` in `instance.yaml` (`enabled`, `subject`, `sa_email`, `group_prefix`, `admin_group`) |
| Credential | Keyless, only on Google Cloud | A service-account key in the vault, or keyless |
| Environment variables | Read | Ignored |

An instance configured by environment variables keeps working as it does
today until an admin turns the managed source on. Saving the settings does not
change the mode; only **Turn on** does. When it turns on, Agnes copies any
setting you left blank from the environment first, so the behaviour does not
change silently. An admin group you cleared on purpose stays cleared: a blank
field never gives anyone more access than the environment did. `GOOGLE_ADMIN_SDK_MOCK_GROUPS` still short-circuits the fetch
in either mode, for development and CI.

The source needs the Postgres app-state backend; on the DuckDB backend its
endpoints answer `501 requires_postgres_backend`. DuckDB instances keep the
environment path.

### Key or keyless

- **Keyless** (the default): the VM's service account signs the delegation
  token through the IAM `signJwt` API. It works only on Google Cloud. The
  service account is read from `sa_email`, or from the metadata server when
  that is empty.
- **Key**: an admin stores a service-account JSON key in the vault. Agnes
  signs the delegation token with it, so the instance does not need to run on
  Google Cloud. A stored key wins over keyless; `sa_email` is then ignored.
  Until the source is turned on, only **Test** uses the key; the sync keeps
  running from the environment, keyless.
  Removing the key returns the source to keyless and does not turn it off.

The key is stored encrypted in the vault (row
`group_sources/google_service_account_key`), so the server needs
`AGNES_VAULT_KEY` before it can be saved. It is write-only: no endpoint
returns it. The panel shows only the key's `client_email`. Agnes checks on
save that the file is a service-account key (`type`, `client_email`,
`private_key`, `token_uri`).

### Set it up

| Step | Panel (`/admin/server-config`, Access, Google card) | CLI |
|---|---|---|
| 1. Send the request text to the Workspace admin (below) | **Copy request for IT** | `agnes admin group-source google request` prints it |
| 2. Enter the admin email to impersonate; optionally the service-account email, the group prefix and the admin group, then save | Fields, then **Save** | `agnes admin group-source google configure --subject <email> --sa-email <email> --prefix <prefix> --admin-group <group email>` |
| 3. Optionally upload the service-account key | **Upload key** | `agnes admin group-source google set-key --file key.json` (or stdin; never on the command line) |
| 4. Test: Agnes lists the groups of your own address and shows which match the prefix | **Test** | `agnes admin group-source google test` (`--login` for another address) |
| 5. Turn the source on | **Turn on** | `agnes admin group-source google enable` |

Other commands: `show`, `clear-key` and `disable`. **Turn on** runs the test
for your own address with the saved settings and enables the source only if it
passes. Saving changes the settings and nothing else. Changing the admin email
(`subject`) while the source is on turns it off, without removing
memberships, so the new subject is tested before it is used. **Test** and
**Turn on** each allow 20 requests per hour per client IP. The settings other
than the key are changed by a super admin when super admin mode is on; an
admin can read the status and run **Test**.

### What the Workspace admin does

The request from step 1 contains these steps:

1. Create a service account in a Google Cloud project, and either create a
   JSON key for it (for an instance off Google Cloud) or, on Google Cloud,
   let the VM service account sign for itself.
2. Enable the Admin SDK API in that project.
3. In `admin.google.com`, under Security, API controls, Domain-wide
   delegation, add the service account's numeric client ID with the scope
   `https://www.googleapis.com/auth/admin.directory.group.readonly`. Only a
   Workspace super admin can do this.
4. Name the Workspace admin whose address Agnes impersonates. That account
   needs directory read privileges; a regular user gets `403` even with the
   delegation in place.

### Group names and the prefix

Nothing about storage changes. Each Workspace group becomes a group named
with the lowercased group email, `created_by='system:google-sync'`, with
memberships `source='google_sync'`. A group of that name that already exists
is adopted and its description is never rewritten.

- The group prefix is matched against the local part of the group email,
  lowercased. Empty, every group is mirrored.
- With a prefix set, sign-in follows the same
  [login gate](auth-groups.md#filtering-and-storage) in both modes, checked
  before an account is created: a person in no group that matches the
  prefix, or in no group at all, is refused (`not_in_allowed_group`). When
  Google cannot be asked (an Admin SDK error, no usable key or keyless
  identity), only an existing account whose last sync, at most 7 days old,
  holds a group under the current prefix signs in; anyone else is refused
  (`group_check_unavailable`). While the prefix is set, the magic link
  creates no new accounts. Outside sign-in, an empty or failed answer never
  clears memberships.
- The admin group is a Workspace group **email**, lowercased. Its members
  also hold the Admin role. Unlike Okta and Entra, which take the group's
  directory ID, Google matches by email. Empty, the default, means no group
  confers Admin.

### Deleted Workspace user

With the switch off, a failed fetch writes nothing, so a person deleted from
Workspace keeps their Google groups until an admin removes them.

With the switch on, Google answering `404` for a person's groups means the
user no longer exists. Agnes removes that person's `google_sync` memberships
at the next refresh and records the outcome `user_gone`, audited as
`auth.refresh_groups`. A person who is only suspended still exists and keeps
their groups. A refused request, a timeout or a server error writes nothing.
At sign-in a `404` counts as no groups, so with a prefix set the person is
refused (`not_in_allowed_group`); the other failures follow the outage rule
above.

### Test errors

**Test** and **Turn on** report one of these codes with a hint.

| Code | Meaning | Fix |
|---|---|---|
| `not_configured` | No admin email is saved, or there is neither a key nor a keyless identity. | Save the admin email; upload a key off Google Cloud. |
| `bad_key` | The stored key is not usable. | Upload the key file again. |
| `delegation_denied` | Google answered `unauthorized_client`: the delegation entry is missing, or has the wrong client ID or scope. | Add the entry with the service account's client ID and the scope above. |
| `token_rejected` | Google did not accept the token. | Check the admin email and the server clock. |
| `signing_not_granted` | Without a key, the service account may not sign its own tokens: Google answered `PERMISSION_DENIED` to the IAM signing call. The hint names the account. | Grant the account the Service Account Token Creator role on itself: Google Cloud console → IAM → Service accounts → the account → Permissions. |
| `permission_missing` | The Admin SDK answered `403`. | The impersonated user needs directory read privileges; enable the Admin SDK API. |
| `user_not_found` | No Workspace user has the tested address. | Test an address that exists. |
| `rate_limited` / `server_error` / `network` / `bad_response` | Google could not be used right now. | Retry later; check egress to `oauth2.googleapis.com` and `admin.googleapis.com`. |

### Turning it off

**Turn off** (`agnes admin group-source google disable`) writes
`enabled: false` and removes every `google_sync` membership, the Admin role
mapped by the admin group included; the count is shown. Groups and the grants
given to them stay. **With the source off the prefix sign-in gate no longer
applies**: nobody is refused for lacking a group that matches the prefix,
and the magic link creates accounts again for `auth.allowed_domain` addresses
(unless an Entra group prefix is set). No Google groups are read at all. Once the source has been turned on, the
environment variables stay ignored while the `google_group_source` switch is
on, so turning the source off does not bring the environment path back; to
return to it, turn the switch off.
Turning the source back on restores memberships at each person's next sign-in
or within 15 minutes of their next request.

### Limits

- One Admin SDK `groups.list` call per active user every 15 minutes, as before.
- The generic server configuration editor cannot change `group_sources.google`
  other than leaving its stored values as they are. Use the card or
  `agnes admin group-source google`.

## Permissions for groups and for people

A Group Source reads groups. With directory sync on
(`directory.sync.enabled`, [`app/user_docs/admin-directory.md`](../app/user_docs/admin-directory.md))
the same credentials also read people, which needs a second permission. A
missing one never stops the other read: the Sync tab, the Directory banner, the
group source page, `agnes admin directory sync status` and
`admin_directory_sync_status` show a `groups` part and a `people` part per
provider, each saying what works, the permission, where to grant it and what
stops without it. The group source `GET` routes carry the same report as
`sync_report`.

Entra:

| | Groups | People |
|---|---|---|
| Permission | `GroupMember.Read.All` and `User.Read.All` (application) | `User.Read.All` (application) |
| Where | App registrations → API permissions → Microsoft Graph → Application → grant admin consent | The same page |
| Without it | Group memberships from Entra are not refreshed; people keep the groups they had | No titles, managers, units or status changes from Entra; no "Only in Entra" list; when the group refresh is refused too, the People part says group memberships stop refreshing as well |

With sign-in only (no Group Source app credentials) the People part reads "Not
configured: add the Entra Group Source app credentials with User.Read.All.",
and the Groups part says groups are read at sign-in rather than "Not set up".

Okta:

| | Groups | People |
|---|---|---|
| Permission | user mode: `okta.users.read` (a token refusal) or the Read-only Administrator role (a `403` after the token); group mode: `okta.groups.read` | `okta.users.read`, or the Read-only Administrator role when Okta refuses the read with a token that already holds the scope |
| Where | Applications → the Agnes app → Okta API Scopes → Grant the scope; Admin roles → assign the Read-only Administrator role | The same pages |
| Without it | Group memberships from Okta are not refreshed; people keep the groups they had | The same as Entra for Okta; in user mode group memberships stop refreshing too (one token for both); in group mode, only people in the mirrored groups (state `partial`) |

In group mode a `403` on the group listing comes with a token that already holds
`okta.groups.read`, so it is reported as an error naming the admin role or the
group IDs to enter, never as `okta.groups.read` missing. With a custom
directory sync address, group mode never falls back to the mirrored groups.
An app with no admin role at all cannot read the mirrored groups either, so the
People part says nobody is read and names the role, instead of `partial`.

Google:

| | Groups | People |
|---|---|---|
| Permission | `https://www.googleapis.com/auth/admin.directory.group.readonly` | `https://www.googleapis.com/auth/admin.directory.user.readonly` |
| Where | Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope | The same entry: add the second scope |
| Without it | Groups are not read from Google (`delegation_denied`, a missing permission naming this scope) | No titles, managers, units or status changes from Google; no "Only in Google" list |
| A `403` after the token | The token proves the scope; the admin address may not read groups or the Admin SDK API is off: a missing permission naming read access for the admin address | An error in words: a Workspace admin role that may read users and the Admin SDK API, never the scope |
| Signing, keyless only | Service Account Token Creator on the service account itself: Google Cloud console → IAM → Service accounts → the account → Permissions → Grant access | The same grant |
| Without signing | Agnes cannot get a Google token, so no groups or people are read from Google (`signing_not_granted`) | The same |

A stored service account key signs by itself, so the signing row applies only
without a key. A custom Google `base_url` for directory sync needs a stored
key: keyless with a custom address answers `keyless_custom_address`, so a real
Google token never goes to a custom host.

A failed group refresh records why it failed (`unavailable:<code>`) for Google
as it does for Okta and Entra, so the groups part names a missing permission
too. Per-person outcomes (a Workspace user with no groups, `user_not_found`)
never turn the Google groups part into a failure, as the per-person outcomes of
Okta and Entra do not; the Google card's **Last failure** shows only
`unavailable:<code>` outcomes. A failed profile read written with a group
refresh shows as "The last profile read with a group refresh failed." and the
reason in words, and never counts as the company-wide pass failing. The first
time a permission is reported missing (Google signing included) the instance
audits `directory.permission_missing`, and `directory.permission_granted` when
the next good read clears it, or when a later refusal proves the token was
issued with it. When one missing permission takes the place of another without
such proof (a Google scope followed by a refused signing), the new
`directory.permission_missing` row names the earlier one in `replaces`. A
refusal at Okta's token step is not proof. A Google `403` with a rate-limit
reason is `rate_limited`, never a missing permission. While the People section is off, the group source pages show
only the Groups part.

## Admin from a directory group

By default no directory group confers Admin. Each group source, Okta and
Microsoft Entra ID, has one optional **admin group**: set it to a group's ID
and everyone in that group also holds the Admin role. It is the group's own ID
and never its name, so renaming the group in the directory cannot silently
change who is an admin. Empty, the default, turns the mapping off; an instance
that never sets it behaves exactly as described elsewhere on this page. Google
group sync has its own mapping of one Workspace group to Admin, set by the
group's email (`AGNES_GROUP_ADMIN_EMAIL`, or `admin_group` once the managed
Google source is on, see [Google Workspace](#google-workspace)); it is not
described by the table below and the rest of this section does not apply to
it.

| | Okta | Microsoft Entra ID |
|---|---|---|
| The ID | the Okta group ID, for example `00g27txmvahEr5b0B1d8` (it ends the group page's URL in the Okta admin console) | the group's object ID, a GUID such as `11111111-2222-3333-4444-555555555555`, shown on its Entra page |
| Panel (`/admin/server-config`) | Okta group sync card, **Admin group**, then **Save** | Entra group sync card, **Admin group**, then **Save** |
| Set from the CLI | `agnes admin group-source okta set --admin-group <id>` | `agnes admin group-source entra set --admin-group <id>` |
| Clear | `--admin-group ""` | `--admin-group ""` |
| Show | `agnes admin group-source okta status` (`Admin group:`) | `agnes admin group-source entra status` (`Admin group:`) |
| Check | **Test** and `okta test` | **Test with my login** and `entra test` |

Saving it does not turn the source off, and the setting cannot be changed
through the generic server configuration editor, only here, where the change is
audited as `group_source.config_update` with the group ID. Both sources write
it through the same code: `apply_fetch(..., admin_key=...)` in
`app/auth/group_sources/apply.py`, so the guarantees below are identical.

What it does:

- A member of that group also holds the Admin role. Agnes writes it in the same
  refresh as the person's other memberships from that source, as a membership
  of that source (`okta_sync` or `microsoft_sync`), next to the mirrored group
  (`okta:<id>` or `entra:<id>`), which the person keeps. It adds a membership
  to the existing system Admin group and never creates one; a directory group
  that is literally named "Admin" still maps to nothing.
- The group must be one Agnes reads. For Okta in group mode it must be found by
  the group prefix or listed in the group IDs. For Okta per user and for Entra,
  a group the prefix skips is not mirrored and so confers nothing. **Test** and
  `test` report whether the admin group was read (its name and, for Okta in
  group mode, its member count), whether the tested login is in it, and warn
  plainly when it cannot be read, because then nobody gets Admin from it.
- Entra reads a person's transitive groups, so a member of a group nested in
  the admin group also gets Admin. Okta has no nested groups, so only direct members count.
- Removing someone from the directory group removes the Admin membership at
  their next refresh, within about 15 minutes of their next request; the
  request that starts that refresh is still served with the groups they held.
  A suspended, disabled or deleted directory user loses every membership of
  that source, Admin included.
- When the directory cannot be reached, the refresh changes nothing: nobody
  gains or loses Admin because of an outage. The admin group follows the same
  rule as every other group when only it fails: Okta leaves a group it refuses
  or no longer finds out of the refresh and keeps memberships already held from
  it (see the group-mode notes above), Admin included.
- Turning the source off removes every membership that came from it, the Admin
  ones included. Clearing or changing the admin group takes effect the same way
  as a removal, at each person's next refresh.
- An Admin membership with any other origin is never touched: one added by
  hand on Access or with `agnes admin group add-member`, one from Google group
  sync, and the first admin set up when the instance was deployed. A person who
  was added by hand and is also in the directory group keeps the hand-added
  membership when they leave the group. A person who already holds Admin
  through a directory cannot be added by hand (`409 User already a member`);
  add them by hand first, or remove them from the directory group first.
- The Admin membership that came from a directory is read-only on Access: it
  cannot be removed there, change the directory group instead. The last-admin
  guard on Access does not apply to a removal that a directory drives, so
  **keep at least one admin added by hand who does not rely on a directory**
  (the break-glass admin). If the directory, the app's access or the group is
  lost, that account is how you get back in.
- Only people who get groups from the source at all can get Admin this way: for
  Okta, accounts with a verified Google or external SSO sign-in (see
  [Who gets groups](#who-gets-groups)); for Entra, see
  [Who gets groups, and how a user is identified](#who-gets-groups-and-how-a-user-is-identified).
  Service accounts never do.
- Entra shares its `microsoft_sync` rows with the Microsoft sign-in group sync
  ([`auth-microsoft-oauth.md`](auth-microsoft-oauth.md)), which replaces the
  whole set on every Microsoft sign-in. While the Entra source is on with an
  admin group, the sign-in sync applies the same rule to the groups the token
  returns (the source's group prefix included, and only for a sign-in through
  the source's own tenant and a mapped group row a directory sync owns), so a
  sign-in keeps the Admin membership of someone in the admin group instead of
  dropping it until the next refresh.
