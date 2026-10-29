---
name: sharepoint-test-tenant
description: Stand up an isolated Microsoft 365 trial tenant with SharePoint for testing the Agnes SharePoint connector, create the Graph app registrations Agnes connects with, fill it with the fictional enterprise corpus from keboola/agnes-sharepoint-corpus. Use only when the user explicitly asks to set up, fill or tear down a test SharePoint tenant, or to test against, connect an Agnes to or reuse the existing Keboola test tenant.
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

## The tenant that already exists

Check this before anything else: Keboola already has a test tenant, and most
requests ("test against the test tenant", "connect dev to it") are about it,
not about building a new one. Ask the person for its domain and ID, its app
registrations, its certificate files and where the admin login is kept; none
of that is written in the repository.

- **Shape.** It holds a production-shape mirror site (about a million items,
  a few hundred ACL sets) and a small fixture with eight personas for the
  access scenarios in the E2E test plan artifact. Never wipe the mirror, it
  took a long time to load, and put the ACL baseline back after any test.
- **Trial.** It is a trial: check the end date before planning work, a lapsed
  tenant is deleted after about five weeks with everything in it.
- **Apps.** Apps for loading, crawling, ACL walks and dev sign-in already
  exist in it. Ask for their certificates instead of creating new apps.
- **Dev instance caveat.** The shared dev instance may have a SharePoint
  connection that points at another tenant. Compare the connection's
  `tenant_id` (`agnes admin connection list --json`) with the tenant you were
  given before assuming it reaches it, and ask before replacing a connection or
  changing its Microsoft sign-in.
- **CLI version.** A dev server refuses sign-in from an older `agnes` CLI.
  Install the server's own wheel into a separate venv (`GET /cli/latest` names
  it under `/cli/wheel/`, percent-encode the `+`) and keep a separate
  `AGNES_CONFIG_DIR` and `AGNES_SERVER` so the other login survives. Do not run
  `agnes self-upgrade` in the repository venv, worktrees share it.
- **The production customer instance is read-only** from here. Every change in
  the tenant goes in `TENANT_CHANGES.md` with its undo, kept in the git-ignored
  `.scratch/` of the person doing the work and shared with whoever else uses
  the tenant.

Run every command from the repository root with
`S=.claude/skills/sharepoint-test-tenant/scripts` set; the commands below call
the scripts as `$S/<script>`.

## Rules that are not optional

1. **Never touch the production tenant.** Identify a tenant by its ID or
   `*.onmicrosoft.com` domain, never by display name. The scripts that drive the
   m365 CLI (`create-cli-app.sh`, `setup-apps.sh`, `fill-corpus.sh`) call
   `require_tenant` and refuse to run against any other tenant; keep it that way.
   `smoke.py` asks the `TENANT_ID` authority for its tokens, so it cannot reach
   another tenant. `browser.sh`, `cdp.py` and `genpass.py` call no Microsoft API;
   the browser is kept apart by its own profile (rule 2).
2. **Isolated browser only.** All portal work happens in the Chrome started by
   `$S/browser.sh` (own profile, CDP port 9333). The user's normal browser
   has a production Microsoft session and admin pages can silently open *that*
   tenant. Do not use `m365 setup` or `--authType browser`: both open the
   default browser, and `m365 setup` also signs in against tenant `common`.
   Use device-code login and open the device page in the isolated browser.
3. **The user does these, not you:** payment card, e-mail and SMS verification
   codes, MFA enrolment on their phone, and accepting the Microsoft Customer
   Agreement (the "Next"/"Start trial" buttons that say so). Fill everything
   around them, then hand over.
4. **Secrets never reach the terminal, the repo, or Slack.** Passwords are
   generated with `$S/genpass.py` into a 0600 env file and filled from it
   inside the browser snippet; keys stay under `SECRETS_DIR`
   (default `~/.local/share/agnes-sharepoint/<tenant-id>/`). The user moves them
   to 1Password.
5. **Admin grants need the user's explicit go-ahead each time**: creating a
   Global Administrator, app registrations with admin consent, and changing
   folder permissions. Say exactly what will be
   granted, wait for "go ahead", and if Claude Code's permission check still
   refuses, stop and hand the command to the user — never re-slice it to get
   past the check.

## Steps

| # | What | How |
|---|---|---|
| 1 | Sign up for the trial | [references/tenant-signup.md](references/tenant-signup.md) (browser, with the user) |
| 2 | Day one: stop auto-renewal, MFA, break-glass admin, domain check, reminder | same file, *Day one* |
| 3 | Admin CLI | `npm i -g @pnp/cli-microsoft365`, then `TENANT_ID=… $S/create-cli-app.sh` and the device-code login it prints |
| 4 | Graph apps | `TENANT_ID=… $S/setup-apps.sh` → `sp-loader` (`Sites.ReadWrite.All`) + `sp-crawler` (`Sites.Read.All`) |
| 5 | Test site + smoke test | [references/verify.md](references/verify.md) |
| 6 | Fill with the corpus | `TENANT_ID=… TARGET=… SP_HOST=… OWNER_UPN=… $S/fill-corpus.sh` |
| 7 | Connect Agnes | *Connecting Agnes* below |
| 8 | Restricted folders (optional) | [references/permissions.md](references/permissions.md) |
| 9 | Teardown | [references/teardown.md](references/teardown.md) |

## Scripts

The m365 scripts source `common.sh`. It creates `SECRETS_DIR` (mode 0700),
sets umask 077 so every file they write is private from the start, and provides
`require_tenant`, which fails closed when the m365 CLI is signed into any tenant
other than `TENANT_ID`.

- `browser.sh [url]` launches a visible Chrome with its own profile
  (`M365_PROFILE`, default `~/.chrome-profiles/m365-test-tenant`) and CDP port
  (`M365_CDP_PORT`, default 9333). A fresh profile is the point: a browser that
  already holds a production Microsoft session can silently open the production
  admin center. If the process listening on the port was not started with that
  profile, it stops instead of reusing it.
- `cdp.py` drives that Chrome. It reads an async Python snippet on stdin, with
  `page` bound to the most recent non-internal tab (`page.context.pages` has all
  of them); `return` a value to print it. It refuses to attach unless the process
  that owns the listening CDP socket was started with `M365_PROFILE`. Never read back or print password
  fields; fill secrets from a file inside the snippet.

  ```bash
  .venv/bin/python $S/cdp.py <<'PY'
  await page.goto("https://admin.cloud.microsoft")
  return (await page.inner_text("body"))[:800]
  PY
  ```
- `genpass.py <file> <VAR_NAME> [length]` writes a random password (default 24
  characters, at least 12, all four character classes) into a 0600 env file
  without printing it. Other lines are kept; an existing `VAR_NAME` line is
  replaced.
- `create-cli-app.sh` creates the "CLI for M365" app registration the way
  `m365 setup` would, but pinned to the tenant and signed in with a device code.
  The first sign-in uses Microsoft's public Azure CLI client ID only to bootstrap.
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
  When `config/targets/<TARGET>.yaml` already exists with other values (another
  tenant, host or loader key), it stops rather than upload with the old ones;
  pick a new `TARGET` or delete the stale file. It also stops when
  `sp-loader.crt` does not match `LOADER_THUMBPRINT` or `sp-loader.key` does not
  belong to that certificate, which means a key was replaced without re-running
  `setup-apps.sh`.
- `smoke.py` proves both apps work and are separated (see
  [references/verify.md](references/verify.md); run it with the repo venv, which
  has msal and httpx). A 403 alone proves nothing: missing consent, propagation
  delay and a wrong drive all give 403. Only a crawler 403 and a loader 201 on
  the same URL show the separation. It never prints a token or key.

Record every non-secret ID as you go (tenant ID, domain, app IDs, thumbprints,
order number, trial end date) in `SECRETS_DIR/tenant.md` and repeat them to the
user at the end.

## The corpus

`$S/fill-corpus.sh` clones (or fast-forwards) `keboola/agnes-sharepoint-corpus`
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

## Beyond the small corpus

Two larger setups live in the same corpus repo. This skill does not run them; when
the user asks for one, follow the repo's own documentation after steps 1–5 here.

- **Production-shape mirror**: a library with the item count, folder shape and
  scope-root permissions of a measured production library (~1.16 M items, 467
  scope roots), loaded through the SharePoint Migration API from a self-deleting
  GCP VM and checked against the production profile. It needs a loader app with
  Graph and SharePoint `Sites.FullControl.All`, a GCP project with a bucket and
  two secrets, and about half a day. Steps, prerequisites and known problems:
  README section *Load the mirror into a tenant*.
- **Delta and permission research lab** (`deltalab/README.md`): re-runs the
  experiments behind `docs/sharepoint-delta-and-permissions.md` (delta feed,
  change log, webhooks, Sites.Selected roles) on lab sites of their own. It
  creates its own apps and sites and logs every tenant change before making it.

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
