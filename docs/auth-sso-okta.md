# External SSO sign-in through Okta (the `okta` preset) — setup + trust model

The `sso` provider (`app/auth/providers/sso.py`) offers one optional,
customer-owned OpenID Connect sign-in per instance. Which identity provider it
talks to is a **preset** on the config: `entra` (Microsoft Entra ID, located by
tenant ID — [`auth-sso-entra.md`](auth-sso-entra.md)), `okta` (located by the
org's issuer URL — this page) or `generic` (any other OIDC issuer; same code
path as `okta`, so everything below applies to it too). Everything is
configured by an admin **at runtime** — `/admin/server-config` → *External SSO
sign-in* or `agnes admin sso …` — and read live from the database: a preset
change, secret rotation or re-pointed issuer takes effect on the next login
attempt, no restart.

**Requires the Postgres app-state backend.** On a DuckDB-backed instance the
admin API answers a typed `501 requires_postgres_backend` and the provider
reads as unavailable.

## What the customer's Okta admin sets up

Three steps; `agnes admin sso status` and the admin panel print this list
with the instance's own redirect URI filled in.

1. In Okta Admin → Applications, **Create App Integration** → *OIDC - OpenID
   Connect* → *Web Application*. Grant type: authorization code. Sign-in
   redirect URI: `https://<agnes-host>/auth/sso/callback` (one per hostname
   users sign in from — each host sends its own callback). Sign-out redirect
   URIs are not needed.
2. **Assign the app** to the people or groups who should reach this instance.
   Okta refuses everyone else before the sign-in ever reaches Agnes, so this is
   the customer-side gate; Agnes's domain allowlist (below) is the second.
3. Hand the Agnes admin the **issuer URL**, the **client ID**, the **client
   secret** and the **email domains** of the people who will sign in.

The issuer is the base URL of the authorization server the app uses:

| Authorization server | Issuer URL |
|---|---|
| the org server (the default for *Web Application* integrations) | `https://<org>.okta.com` (or `https://<org>.okta-emea.com`, …) |
| a custom authorization server | `https://<org>.okta.com/oauth2/<server-id>`, e.g. `…/oauth2/default` |
| a custom domain in front of either | the same shape on the custom domain, e.g. `https://login.example.com` |

Agnes fetches `<issuer>/.well-known/openid-configuration` and refuses a
config whose discovery document publishes a different `issuer` than the one
entered — enter it exactly as Okta publishes it (no trailing slash is needed;
one is tolerated). The `groups` claim does **not** have to be turned on: group
memberships come from the [Okta group source](auth-group-sources.md), not from
the token.

No custom claim mapping is needed. The default scopes `openid email profile`
put `sub`, `iss`, `aud`, `email` and `name` into the ID token, and those plus
`email_verified` are all the sign-in reads. **`email_verified` must be `true`**
— a sign-in where it is `false` or absent is refused (`sso_email_unverified`),
because the first sign-in attaches to an existing account by email and an
unverified address must never do that.

Okta's org authorization server leaves `email_verified` out of the ID token
and returns it only from the userinfo endpoint. When the ID token has no
`email_verified` claim, Agnes asks the discovery document's
`userinfo_endpoint` with the access token from the same exchange, and takes
`email_verified` from that answer only when its `sub` equals the ID token's
`sub` and its `email` equals the ID token's `email`. The endpoint must be an
`https://` URL on the issuer's host, and the request goes through the same
guarded HTTP client as the rest of the sign-in. An endpoint off the issuer's
host, an error response or an unreachable endpoint ends the sign-in with
`sso_oauth_failed` (the server log names the cause), not with a claim about
the user's email. An explicit `email_verified: false` in the ID token is final
and the userinfo endpoint is not asked. A generic provider that publishes the
claim in neither place, or publishes no userinfo endpoint, has to be
configured to emit it.

Where the issuer may point is restricted, because the server fetches it:
the host must be a public name (not an IP literal, `localhost`, or a name
that resolves to a private, loopback, link-local or reserved address), and
the discovery document's `authorization_endpoint`, `token_endpoint` and
`jwks_uri` must all be `https://` URLs on the issuer's own host (an Okta
custom domain and a custom authorization server both keep them there). A
discovery document that carries HTTP client options at its top level
(`proxy`, `verify`, `timeout`, `headers`, `token_placement` and the like) is
refused as well, because the OAuth library would apply them to its own
requests. The checks run when the config is saved, in *Test config*, and
again on every sign-in before the client secret is sent anywhere; every
request the sign-in makes to the issuer goes through the same guarded HTTP
client the Okta group source uses (DNS pinned at connect time, `https://` only,
redirects re-validated). An identity provider on a private network is
reachable only when the operator lists its host in
`security.ssrf_allowed_hosts`; the allowlist admits private-network
addresses, never loopback, link-local or reserved ones.

## Configure, prove, enable

1. **Save the config** (disabled): preset, issuer, client ID, provider name
   (the name only — the login page renders it as *Continue with {name}*),
   allowed email domains.
   ```bash
   agnes admin sso set --preset okta --issuer https://example.okta.com \
       --client-id <client-id> --display-name "Example" --domains "example.com"
   ```
2. **Store the client secret** (hidden prompt; encrypted at rest under
   `AGNES_VAULT_KEY`, never echoed back by any endpoint):
   ```bash
   agnes admin sso set-secret
   ```
3. **Probe the config server-side** — validates the issuer URL, checks the
   secret decrypts, fetches the discovery document and compares its `issuer`
   with the configured one:
   ```bash
   agnes admin sso test
   ```
4. **Run the admin test sign-in** (web UI: *Test sign-in* on the SSO panel,
   i.e. `GET /auth/sso/login?mode=test`): admin-only, works **before**
   enabling and independent of `auth.providers`, completes the real code
   exchange and renders the resolved email, the Okta user ID (`sub`), the
   issuer (`iss`), the domain-allowlist verdict and which Agnes account the
   login *would* attach to — **without** creating a user, writing an identity
   or issuing a session.
5. **Enable** — instantly reversible:
   ```bash
   agnes admin sso set --enable
   ```
   The button appears on the login page immediately — **unless the instance
   pins `auth.providers`**, in which case add `sso` to it (see
   [`auth-sso-entra.md`](auth-sso-entra.md) → *Configure, prove, enable* for
   the `agnes admin config apply` recipe; it is the same for every preset).

Switching an existing config between presets is one `set` with the other
locator: `--preset entra --tenant-id <guid>` or `--preset okta --issuer
<url>`. The locator the preset does not use is cleared.

## How a user is identified — `sub`, pinned to the issuer

On every sign-in Agnes validates the ID token's signature against the
issuer's published keys, its `iss` against the discovery document's issuer
(which the config was checked against), its `aud` against the client ID and
its expiry — and then, as a second, explicit check in its own claim
evaluation, compares `iss` with the configured issuer and `aud` with the
client ID again. The stable user identity is the token's **`sub`**, which for
Okta is the Okta user ID (`00u…`), the same value the Okta management API
reports as the user's `id`. Email comes from the `email` claim and is accepted
only with `email_verified: true`, read from the ID token or, when the ID token
does not carry it, from the userinfo endpoint as described above; the display
name comes from `name`.

The binding is stored in `user_external_identities` as
`(provider_type='okta_oidc', tenant_id=<issuer>, subject=<sub>)` — the issuer
takes the tenant slot, and the generic preset stores `generic_oidc` in the
same shape. It follows the same rules as the Entra preset:

- **First sign-in** attaches to an existing Agnes account by email
  (case-insensitively) or creates one with `Everyone` membership only — after
  the domain allowlist has passed.
- **Every later sign-in** matches by `(provider_type, issuer, sub)` first.
  Subject binding beats email: an email change in Okta cannot re-target the
  login onto a different existing account.
- **An email changed in Okta** is followed by the account (unless the
  `sso_email_follow` switch is turned off), but only when no other account
  holds the new address, nothing is stored under it yet (no chat, upload,
  access list entry, workflow person or connection owner names it), neither
  the old nor the new address grants admin rights by address
  (`access.super_admins`, `SEED_ADMIN_EMAIL`), and the account is a person.
  The rename runs right after the sign-in response: this sign-in completes
  under the old email, the person's running conversations are stopped, and
  the account carries the new email moments later. The database change
  commits first and the chat workspace folder moves right after it; if that
  move fails, the account keeps the new email, the unfinished move is
  recorded, and the person's next sign-in finishes it (so does repeating
  `agnes admin change-email <user id> <same address>`, which then only moves
  the files). If the rename itself fails, nothing changed and the next
  sign-in tries again. Otherwise the account keeps its
  email and the admin sees an `sso.identity.email_drift` audit row whose
  `reason` (`email_taken`, `address_has_references`, `privileged_address`,
  `not_a_person`, `invalid_email`, `other_email_sign_in`) says why; `email_taken` means a second
  account holds the address, and the fix is to merge it into this one;
  `address_has_references` means records already exist under the address,
  and an admin decides: `agnes admin change-email --dry-run` lists what the
  account would adopt, and the same command without `--dry-run` applies it. `other_email_sign_in` means the instance also offers Google,
  Microsoft or Keboola sign-in, which find the account by email: renaming it
  would send the next such sign-in under the old address to a new account,
  so an admin changes the email with `change-email` instead. With the
  `sso_email_follow` switch off the drift is only logged.
  Okta is trusted: when a linked user starts asserting an address no account
  holds yet (from an allowed domain), the account takes it, and the person
  who really owns that address is later refused with `sso_identity_conflict`
  at their first sign-in. Correct the address in Okta and rename the account
  back (`agnes admin change-email`); do not unlink it, or the owner's next
  sign-in would attach to that account by email. Renaming back moves
  everything stored under the contested address to the old one, including
  anything created under it in the meantime.
- **A different Okta user** resolving to an already-bound mailbox is refused
  with `sso_identity_conflict` (email recycling after offboarding); recovery
  is `agnes admin sso unlink <user-id>` or deactivating the old account.
- **A binding from a previously configured preset or issuer** (the instance
  used to sign in through Entra, or through another Okta org) is replaced on
  the user's next successful sign-in, loudly logged — exactly as a re-pointed
  Entra tenant is.

A later step of the design lets the Okta group source take the Okta user ID
straight from this binding instead of matching by login; the source does not
read it yet (see *With the Okta group source* below).

## Trust model — the domain allowlist is the boundary

Whoever administers the customer's Okta org can assert any email for any
user they create. On a user's first-ever SSO login Agnes attaches by email,
so:

- **Before an account links:** `allowed_email_domains` is **required and
  explicit** — it does *not* inherit the instance-level
  `auth.allowed_domain`. List only domains the Okta org is entitled to
  assert (the customer's own domains, never yours). Empty list ⇒ the
  provider cannot be enabled, and the callback fails closed regardless.
- **After an account links:** the identity is pinned to `(issuer, sub)`.

**Allowlisted domains are forced off the local credential doors** while the
config is enabled and `sso` is offered: password and magic-link sign-in
refuse those addresses and send them to the SSO door, so an Okta
deprovisioning really ends the person's access. The full description,
including the accepted risks, is in [`auth-sso-entra.md`](auth-sso-entra.md)
→ *Trust model*; nothing there is Entra-specific except the `tid` pin, whose
counterpart here is the `iss` pin.

Unlike the Entra preset the authorize redirect sends **no `prompt`
parameter** — Okta's `/authorize` documents `none`, `login` and `consent`,
not `select_account`, and an Okta session is per org, so the account picker
Entra needs for multi-session users has no counterpart.

## With Google sign-in on the same instance

The presets do not change which other doors exist. A typical layout for a
customer whose people hold both a Google Workspace account and an Okta
account:

- `auth.providers` names both `google` and `sso`; the login page shows *Continue
  with Google* and *Continue with {label}* side by side.
- Both resolve to the **same Agnes account** when they assert the same
  email: Google by its own domain policy, Okta by the allowlist, and the
  Okta binding attaches to the account Google already created (or vice
  versa). A person may use either door.
- The force-SSO rule applies to the **local** doors only (password, magic
  link). Google remains a way in for the allowlisted domains if its own
  policy admits them — keep `auth.allowed_domain` and the SSO allowlist from
  overlapping if the Okta deprovisioning guarantee must be complete.

## With the Okta group source

[`auth-group-sources.md`](auth-group-sources.md) reads a user's groups from
the Okta API every 15 minutes, for people signed in with Google and with Okta
alike. Today it identifies a user by **login** on the first refresh and stores
the Okta user ID in its own sync state. A sign-in through the `okta` preset
stores the same Okta user ID as the sign-in binding's `sub`, so the two agree
on who the person is; the group source does not yet read the sign-in binding,
which is a later step of the design (`docs/superpowers/specs/2026-10-03-group-
sources-and-oidc-design.md`). An account signed in through Okta counts as a
*verified sign-in* for the source's eligibility rule.

## Captured identities, lifecycle, lockout protection

Identical to the Entra preset: `GET /api/me/external-identity`, the *Linked
identity* line on `/settings/profile` and in `agnes whoami` (which names the
issuer instead of a tenant), `agnes admin sso identities`, `agnes admin sso
unlink`, the last-login-door guard on disable / clear-secret / delete, and
identity rows surviving a config delete. See
[`auth-sso-entra.md`](auth-sso-entra.md) → *Captured identities* and
*Lifecycle & lockout protection*.

## `/login?error=…` codes the `okta` and `generic` presets emit

| Code | Meaning |
|---|---|
| `sso_not_configured` | Provider not configured/complete (or the secret no longer decrypts). |
| `sso_oauth_failed` | The OAuth exchange failed (expired secret, misregistered redirect URI, a token whose signature, `iss`, `aud` or expiry failed validation, Okta-side error). Details are in the server log, `repr()`-escaped. |
| `sso_no_email` | The token carried no `email` claim. |
| `sso_email_unverified` | Neither the ID token nor a matching userinfo answer carries `email_verified: true`. |
| `sso_no_subject` | The token carried no `sub` claim. |
| `sso_wrong_issuer` | The token's `iss` does not equal the configured issuer (belt-and-braces on top of the discovery-pinned validation). |
| `sso_wrong_audience` | The token's `aud` does not name this instance's client ID. |
| `domain_not_allowed` | The resolved email's domain is not in `allowed_email_domains`. |
| `sso_identity_conflict` | A different Okta user already resolves to this mailbox's account, or vice versa — an admin must unlink or deactivate. |
| `deactivated` | The bound Agnes account is deactivated. |

## Common failure modes

- **Saving the config answers 422 `issuer must not resolve to a private …
  address`** → the issuer host is on a private network, or is loopback. The
  sign-in fetches the issuer from the server, so only a public host is
  accepted; a private-network host passes once the operator lists it in
  `security.ssrf_allowed_hosts`, a loopback host (`localhost`, `127.0.0.1`,
  `::1`) is refused even then.
- **`agnes admin sso test` reports `discovery document refused`** → one of
  `authorization_endpoint`, `token_endpoint` or `jwks_uri` in the provider's
  discovery document is not `https://` or is on a different host than the
  issuer. Enter the issuer the document was fetched from (custom domain
  included); a provider that genuinely spreads its endpoints over several
  hosts is not supported.
- **`agnes admin sso test` reports `issuer mismatch`** → the entered issuer
  differs from the one the discovery document publishes: a custom
  authorization server's issuer carries `/oauth2/<id>`, the org server's does
  not; a custom domain publishes the custom domain. Copy the `issuer` value
  the probe printed.
- **`sso_oauth_failed` on every attempt** → the redirect URI registered in
  Okta differs from `https://<agnes-host>/auth/sso/callback` (scheme and host
  must match exactly), or the client secret was rotated in Okta.
- **A person sees Okta's "You do not have access" page** → the app is not
  assigned to them; that is the customer-side gate working.
- **`sso_wrong_audience`** → the client ID saved in Agnes is not the one the
  app integration was created with.
- **Groups do not appear after an Okta sign-in** → groups never come from the
  sign-in; turn on the [Okta group source](auth-group-sources.md).
