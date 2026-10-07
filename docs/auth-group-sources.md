# Group sources: Okta

Agnes can read each user's groups from the Okta API and mirror them as groups
in Agnes. [`auth-groups.md`](auth-groups.md) covers the Google Workspace group
sync; this page covers Okta.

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

Turning the source on runs the test for your own login again and enables the
source only if it passes. The signing key is stored encrypted in the vault, so
the server needs `AGNES_VAULT_KEY` before **Generate key** works. A group
prefix limits which Okta groups are mirrored; leave it empty to mirror all of
them (built-in groups excepted, see below).

Other commands: `agnes admin group-source okta status`, `disable`, `bindings`
and `unlink`.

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
its description. Groups from Okta are read-only in `/admin/access`, and search
finds them by key or by name.

- Built-in Okta groups (type `BUILT_IN`, such as the all-users group) are
  skipped.
- With a group prefix set, only groups whose name starts with it (ignoring
  case) are mirrored.
- An Okta group never maps to Admin or Everyone. Keys are always `okta:<id>`,
  so an Okta group called "Admin" is just another group.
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
membership that came from Okta, and works even when the source is already off.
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
