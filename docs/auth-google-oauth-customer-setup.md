# Google sign-in registered by the customer — what to exchange

Use this shape when the people signing in belong to a **customer's** Google
Workspace rather than the operator's own: the customer registers the OAuth
client in their own Google Cloud project, keeps its consent screen
**Internal**, and hands over the client id + secret. Google then guarantees
that only that Workspace can pass the consent screen at all, which makes
`auth.allowed_domain` a second, narrower gate instead of the only one.

The alternative — the operator's own client with an **External** consent
screen and the customer's domains in `auth.allowed_domain` — is in
[`auth-google-oauth.md`](auth-google-oauth.md) → *Audience: who the client
admits*. Pick one: an instance carries exactly one Google client.

**One Google door per instance.** `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`
is a single client, so handing the Google slot to the customer means the
operator's own staff sign in through a different provider. `password` is the
usual answer — it never checks `auth.allowed_domain`, so an operator account
stays reachable on an instance whose allowlist names only customer domains
(the same asymmetry `POST /api/users` warns about rather than refuses). Give
at least one customer-domain admin a password too: that is the break-glass
door for the day the customer's client is rotated, re-pointed, or deleted.

## Ask the customer's Google admin for this

```
OAuth client for Agnes single sign-on
=====================================
Cloud project:   a Google Cloud project in YOUR organization. A Workspace
                 domain on its own is not enough — the OAuth client lives in
                 a Cloud project, and it is the project's parent
                 organization that decides who "Internal" means
Audience:        Internal  (Google Auth Platform -> Audience)
                 Internal admits only accounts in the Workspace organization
                 that owns the project. It needs no Google verification, has
                 no test-user cap, and never has to be published
Client type:     Web application  (Credentials -> Create credentials ->
                 OAuth client ID)
Redirect URI:    https://<agnes-host>/auth/google/callback
                 (one line per hostname the instance answers on — add the
                 future hostname too if a rename is planned)
Scopes:          openid email profile — nothing else. All three are
                 non-sensitive, so no verification review is involved
Branding:        app name, user support email, developer contact. An
                 Internal consent screen does not list scopes
API controls:    if Security -> Access and data control -> API controls
                 blocks unconfigured third-party apps, allow this app (or
                 tick "Allow access to third-party apps that only require
                 Google sign-in"). A blanket block refuses sign-in scopes
                 too, and surfaces as Error 400: admin_policy_enforced
```

## What comes back

- **Client ID** — public, safe to paste anywhere.
- **Client secret** — over a secret channel; it goes straight into the
  deployment's secret store, never into `instance.yaml` in a repo.
- **The exact email domains their users sign in with.** This becomes
  `auth.allowed_domain`. Derive it from the domains, not from the company's
  website: an address on a domain nobody listed is refused as
  `domain_not_allowed`, and a domain listed by mistake self-provisions an
  account on first sign-in.

**Settle the multi-domain question before the client is created.** Internal is
scoped to the Workspace *account*, not to a domain name — several email
domains pass only when they are secondary domains of that same account. A
group that runs a separate Workspace tenant per company cannot be served by
one Internal client, and there is no second Google slot to give the other
tenants. That case needs an External client (theirs or the operator's) with
every domain in `auth.allowed_domain`, and the allowlist is then the whole
boundary. Ask which shape the customer has.

## The same client for BigQuery passthrough

When the instance reads BigQuery as each person
([`source-permissions.md`](source-permissions.md)), passthrough reuses this
client, so ask the customer's Google admin for three additions:

- the redirect URI `https://<agnes-host>/api/source-credentials/callback`,
  next to the sign-in one;
- the scope `https://www.googleapis.com/auth/cloud-platform.read-only`. It
  is sensitive, which an Internal consent screen accepts without Google's
  verification;
- the app marked **Trusted** under API controls and, where Google Cloud
  session control requires periodic reauthentication, that policy set to
  exempt trusted apps, otherwise the refresh tokens end at every
  reauthentication interval.

**When the customer signs in through Entra or another single sign-on**,
they still register this client, because BigQuery checks Google
identities: every person who queries a passthrough table needs a Google
account with the same
email as their Agnes account, and with the Internal audience above that is
a Workspace or Cloud Identity user of the organization that owns the
client's project. Then the client is for BigQuery only: its redirect URI is
just the `/api/source-credentials/callback` one, its scopes are `openid`,
`email` and `cloud-platform.read-only`, and `auth.allowed_domain` does not
gate it. On the operator side, step 3 and the sign-in checks under *Verify*
do not apply, and step 2 changes nothing for passthrough (keep an existing
`auth.allowed_domain` where the native `microsoft` provider relies on it).
The effective provider list must be set explicitly (unset or empty offers
Google sign-in once the client is configured) and leave `google` out while keeping the
instance's existing sign-in providers and adding none: on an instance that
already offers both, `providers: [sso, password]` under
`auth:` in `instance.yaml`, or `AGNES_AUTH_PROVIDERS=sso,password` where
that override is set, since it wins (`microsoft` instead of `sso` in either
form for the native Microsoft provider). Then the login page shows no Google button and `/auth/google/login`
answers `404`. Once a BigQuery connection or table is `passthrough`, the
check is that a person not connected yet signs in through the single
sign-on in a fresh browser session, passes Google's consent screen and
shows as connected on `/settings/connections`. Where `password` is offered,
the break-glass password account must be on a domain the single sign-on does
not force, since forced domains cannot use the password door; an SSO-only
list keeps the password door closed while the single sign-on is configured
and enabled. A broken client does not break
sign-in here: once the deployed secret is disabled or deleted, **Connect** or **Reconnect** on
`/settings/connections` shows the token-exchange error and leaves the
previous status as it was, and existing connections still show
**Connected** but fail at their next token renewal, until the new secret is
stored and loaded as in step 4; with a deleted client Google shows its own
error page on the connect step (the person is signed in to Agnes and can
open the page they wanted directly), and only a restored client or a
replacement client id, secret and redirect URI fixes it. A
replacement needs the same Workspace API controls for its new client id,
and everyone connected before reconnects on `/settings/connections`,
because their stored grants belong to the old client.
Details:
[`DEPLOYMENT.md` → BigQuery passthrough](DEPLOYMENT.md#bigquery-passthrough-per-user-google-credentials).

## Operator side

1. **Store both values, and grant the VM read access — they are two
   different steps.** The bundled Terraform module's startup script fetches
   `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` from Secret Manager under the
   fixed names `google-oauth-client-id` and `google-oauth-client-secret`, but
   reading them needs a `secretAccessor` binding the module does not create
   for those names on its own: add both to `runtime_secrets`, whose default
   (`["keboola-storage-token"]`) names neither. Setting
   `oauth_secret_name_template` instead moves the deployment to per-VM secret
   names and the module grants `secretAccessor` on those itself — do not do
   both for one name, since two identical bindings fail the apply with
   "already exists". Either way the secrets must exist before the apply.
2. **`auth.allowed_domain`** = the customer's domains as a comma-separated
   **string** (a YAML list raises inside the callback and is swallowed as
   `error=oauth_failed`). Leave the operator's own domain out — it reaches the
   instance through the password door, and keeping it out of the allowlist
   keeps the Google door strictly the customer's.
3. **`auth.providers: [google, password]`** so both doors are offered. Every
   allowed provider renders on the login page, so customer users will see the
   password form as well; point them at the Google button in onboarding.
4. **Restart the app** — the provider captures the two env vars at module
   import. Under the Terraform module the startup script rewrites `.env` on
   every boot, so a reboot is enough; no instance replacement, and
   `deletion_protection` can stay on.

## Verify

```bash
docker compose exec app sh -c 'test -n "$GOOGLE_CLIENT_ID" && test -n "$GOOGLE_CLIENT_SECRET" && echo both set'
```

Test the values, not the variable names. A fetch the VM is not allowed to
make — the missing binding from step 1 — falls back to an empty string rather
than failing the boot, so both names are present in the environment either
way; counting them passes while `is_available()` is false and the login page
quietly offers password only.

Then walk all three refusals, because they fail in different places:

| Attempt | Expected |
|---|---|
| A customer-domain account | signs in, account self-provisions |
| An account on a domain outside `auth.allowed_domain`, inside their Workspace | `/login?error=domain_not_allowed` — Agnes refused it |
| Any Google account outside their Workspace | Google's own `org_internal` error, before Agnes sees the request |

## Ongoing ownership

- **The client is theirs.** They can rotate the secret, change the audience,
  or delete it. On a client that serves Google sign-in, a secret that no
  longer works shows as `/login?error=oauth_failed` for anyone signing in
  through Google, and the
  app log names only the failed token exchange, so check which client and
  secret version the deployment loaded; a deleted client or a narrowed
  audience stops people on Google's own page before Agnes sees them. A
  client used only for BigQuery is described above. Google client secrets do not
  expire on their own (unlike Entra's), so there is no rotation date to
  calendar — but a rotation on their side is an outage until the new value is
  stored and the app restarted. Say so in the handover, and keep the
  break-glass password account from the top of this page.
- **Group sync is independent of who owns the client.** It authenticates as
  the deployment's own service account through domain-wide delegation in the
  customer's Workspace ([`auth-groups.md`](auth-groups.md)) and needs a super
  admin there. Without it a signed-in customer user simply has no groups, and
  RBAC is admin-assigned at `/admin/access`. Do not set
  `AGNES_GOOGLE_GROUP_PREFIX` unless the prefix gate is meant — it turns
  group membership into a login condition.
  The keyless path works only on Google Cloud. An instance elsewhere can use
  the admin-managed Google source with a service-account JSON key held in the
  vault (rollout switch `google_group_source`, off by default; see
  [`auth-group-sources.md`](auth-group-sources.md#google-workspace)). The
  customer's Workspace admin then creates the key and the same delegation
  entry (scope `admin.directory.group.readonly`) instead of granting the
  VM's service account.
