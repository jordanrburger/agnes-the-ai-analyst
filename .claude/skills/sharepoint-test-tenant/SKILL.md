---
name: sharepoint-test-tenant
description: Stand up an isolated Microsoft 365 trial tenant with SharePoint for testing the Agnes SharePoint connector, create the Graph app registrations Agnes connects with, fill it with the fictional enterprise corpus from keboola/agnes-sharepoint-corpus, and give a colleague access. Use only when the user explicitly asks to set up, fill, share or tear down a test SharePoint tenant.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob
---

# sharepoint-test-tenant

End to end: a paid M365 E3 **trial** tenant (not the Developer Program sandbox),
two certificate-based Graph apps, ~1,700 realistic documents across 10 department
sites, a smoke test that proves the apps are separated, and the values to paste
into Agnes's SharePoint connect wizard (`docs/sharepoint-extraction.md`).

An existing tenant may already fit: ask the user before creating a new one. A new
tenant costs a payment card, 30 days of trial, and **about five weeks to delete**.

## Rules that are not optional

1. **Never touch the production tenant.** Identify a tenant by its ID or
   `*.onmicrosoft.com` domain, never by display name. Every script here calls
   `require_tenant` and refuses to run against any other tenant; keep it that way.
2. **Isolated browser only.** All portal work happens in the Chrome started by
   `scripts/browser.sh` (own profile, CDP port 9333). The user's normal browser
   has a production Microsoft session and admin pages can silently open *that*
   tenant. Do not use `m365 setup` or `--authType browser`: both open the
   default browser, and `m365 setup` also signs in against tenant `common`.
   Use device-code login and open the device page in the isolated browser.
3. **The user does these, not you:** payment card, e-mail and SMS verification
   codes, MFA enrolment on their phone, and accepting the Microsoft Customer
   Agreement (the "Next"/"Start trial" buttons that say so). Fill everything
   around them, then hand over.
4. **Secrets never reach the terminal, the repo, or Slack.** Passwords are
   generated with `scripts/genpass.py` into a 0600 env file and filled from it
   inside the browser snippet; keys stay under `SECRETS_DIR`
   (default `~/.local/share/agnes-sharepoint/<tenant-id>/`). The user moves them
   to 1Password. A colleague's credential is always *their* key pair — they send
   only the public `.crt`.
5. **Admin grants need the user's explicit go-ahead each time**: creating a
   Global Administrator, app registrations with admin consent, attaching a
   credential, and changing folder permissions. Say exactly what will be
   granted, wait for "go ahead", and if Claude Code's permission check still
   refuses, stop and hand the command to the user — never re-slice it to get
   past the check.

## Steps

| # | What | How |
|---|---|---|
| 1 | Sign up for the trial | [references/tenant-signup.md](references/tenant-signup.md) (browser, with the user) |
| 2 | Day one: stop auto-renewal, MFA, break-glass admin, domain check, reminder | same file, *Day one* |
| 3 | Admin CLI | `npm i -g @pnp/cli-microsoft365`, then `TENANT_ID=… scripts/create-cli-app.sh` and the device-code login it prints |
| 4 | Graph apps | `TENANT_ID=… scripts/setup-apps.sh` → `sp-loader` (`Sites.ReadWrite.All`) + `sp-crawler` (`Sites.Read.All`) |
| 5 | Test site + smoke test | [references/verify.md](references/verify.md) |
| 6 | Fill with the corpus | `TENANT_ID=… TARGET=… SP_HOST=… OWNER_UPN=… scripts/fill-corpus.sh` |
| 7 | Connect Agnes | *Connecting Agnes* below |
| 8 | Give a colleague access | [references/colleague-access.md](references/colleague-access.md) |
| 9 | Restricted folders (optional) | [references/permissions.md](references/permissions.md) |
| 10 | Teardown | [references/teardown.md](references/teardown.md) |

## Scripts

All of them source `scripts/common.sh`, which fails closed when the m365 CLI is
signed into any tenant other than `TENANT_ID`.

- `browser.sh [url]` launches a visible Chrome with its own profile
  (`M365_PROFILE`, default `~/.chrome-profiles/m365-test-tenant`) and CDP port
  (`M365_CDP_PORT`, default 9333). A fresh profile is the point: a browser that
  already holds a production Microsoft session can silently open the production
  admin center. `cdp.py` runs a snippet from stdin against that browser's page.
- `create-cli-app.sh` creates the "CLI for M365" app registration the way
  `m365 setup` would, but pinned to the tenant and signed in with a device code.
  It requests the full scope set of `m365 setup` minus Azure management and
  Dynamics, whose service principals do not exist in a fresh M365 tenant. Open
  `https://login.microsoft.com/device` in the isolated browser and sign in as the
  Global Admin.
- `setup-apps.sh` (`SECRETS_DIR`, `CRAWLER_PERMS` optional) creates `sp-loader`
  (`Sites.ReadWrite.All`, uploads the corpus) and `sp-crawler` (`Sites.Read.All`,
  what Agnes connects with). It is idempotent: an existing app with the same name
  is reused and an existing key pair is kept. `CRAWLER_PERMS` is a comma-separated
  list of Graph application permissions. Each app gets a `.pem` with certificate
  and private key concatenated, the format Agnes's connector reads.
- `fill-corpus.sh` needs the m365 CLI signed in (it creates the sites) and
  `setup-apps.sh` done (the upload uses `sp-loader`). `CORPUS_DIR` is optional.
- `attach-cert.sh <appId> <file.crt>` attaches a colleague's public certificate.
  They generate the key pair and send only the `.crt`, so the private key never
  leaves their machine. Graph's PATCH replaces `keyCredentials` wholesale and
  existing key material is never returned for re-sending, so the script only
  attaches to an app that has no keys yet.

Record every non-secret ID as you go (tenant ID, domain, app IDs, thumbprints,
order number, trial end date) in `SECRETS_DIR/tenant.md` and repeat them to the
user at the end.

## The corpus

`scripts/fill-corpus.sh` clones (or fast-forwards) `keboola/agnes-sharepoint-corpus`
to `~/dev/keboola/agnes-sharepoint-corpus`, writes `config/targets/<TARGET>.yaml`
there (IDs and key *paths* only), and runs `make build sites upload verify`. The
corpus is a fictional Czech manufacturer, Halvorsen Precision Components:
policies, minutes, specs, contracts, decks (LLM-written, committed as markdown)
plus invoices, POs, payroll, budgets, exports and noise such as drafts, `Copy of`
duplicates, Office lock files, `.dwg` and `.zip`. One site per department,
alias `hpc-<dept>`. Everything is invented, including the personal data that is
there to exercise anonymization. The corpus repo's README documents the
generator; this skill only consumes it. Uploads are idempotent (sha256 state per
target), so re-running after a failure resumes.

## Connecting Agnes

Give the user (or put in the connect wizard at `/admin/data-sources`, after
`sharepoint.enabled: true` in `/admin/server-config`):

- tenant ID, `CRAWLER_CLIENT_ID` from `SECRETS_DIR/apps.env`
- auth = certificate, upload `SECRETS_DIR/sp-crawler.pem` (certificate + private
  key concatenated — the format `connectors/sharepoint/settings.py` expects)
- scope: one `hpc-*` site or `agnes-test` for a first small crawl

`Sites.Read.All` is enough to crawl. Agnes's ACL permissions snapshot needs
`Sites.FullControl.All` (or `Sites.Selected`) and mirrored scopes also need
`GroupMember.Read.All`; add them with `CRAWLER_PERMS=…` on a fresh app, only when
the user wants to test ACLs.

## Finishing

Tell the user, in one list: tenant ID and domain, admin UPN and where its
password file is, trial end date and that auto-renewal is off, app IDs and PEM
paths, site URLs (`https://<host>/sites/hpc-<dept>`), and what they still have
to do themselves (1Password, break-glass MFA method, anything a permission
check refused).
