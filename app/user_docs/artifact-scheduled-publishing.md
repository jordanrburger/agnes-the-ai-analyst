---
title: Publishing an artifact on a schedule
summary: Let a nightly job or a CI pipeline publish a new version of the same artifact under a service account, so the link never changes and nothing depends on one person.
section: Building with {{ brand }}
order: 35
requires: artifacts
---

A report that a script rebuilds every night should not be published with a
person's token. It stops updating when that person's account is deactivated or
removed, or their token expires. Publish it as a **service account** instead: an
account a program uses, created by an admin, that does not depend on any one
person's account.

The job publishes a new **version** of one artifact on every run. The artifact
keeps its reader link, so everyone it is shared with sees the newest report the
next time they open the link.

## Who does what

- **An admin** creates the service account and mints its token, once, and
  mints a new token before the old one expires.
- **The owner of the job** (a data engineer, a CI pipeline) keeps the token as
  a secret and runs the publish script on a schedule.
- **Readers** do nothing: they keep opening the same link.

## 1. The admin creates the service account and its token

[Admin guide: service accounts](/documentation/service-accounts) covers service
accounts in full. In short, create the account from the CLI:

```bash
agnes admin service-account create "Daily sales report" --slug sales-report \
  --purpose "Publishes the daily sales report artifact"
```

Then mint its token with **Mint token** on the account's page in
[People](/admin/users). A token is minted only from your signed-in session in
the browser, so the CLI, which signs in with a token, cannot mint it.

`--purpose` needs **Service accounts for automations** on in Instance settings;
without it, leave `--purpose` out.

- A service account needs **no grant to publish a static report**. Any active
  account may create an artifact, becomes its owner, and may publish new
  versions of what it owns or is an Editor of. Grant its group only what the
  job reads besides, such as a data package.
- Mint the token **without token scopes**: in the **Mint token** dialog untick
  **Only read data**. A `read:data` token reads
  data but cannot publish: the script is refused with "Token scope does not
  allow this request".
- Set the lifetime in the dialog's **Expires after**: 90 days unless your
  instance changed it, at most 365 days. A longer one is refused with
  "expires_in_days must not exceed 365 (1 year)". Note when it expires.
- The token is shown once. Put it straight into the secret store of the system
  that runs the job.
- A token is minted only from an admin's signed-in session, never with another
  token, so the job cannot renew its own token.

## 2. Publish the first version once

Run this once, by hand, with the service account's token. It creates the
artifact, and the service account becomes its owner.

```bash
export AGNES_SERVER={{ server_url }}
export AGNES_CONFIG_DIR=~/.config/agnes-sales-report
read -rs AGNES_TOKEN && export AGNES_TOKEN
agnes auth whoami
agnes artifact create --html report.html --title "Daily sales report"
```

- `AGNES_CONFIG_DIR` points the CLI at a settings folder of its own; never run
  `agnes auth login` with it. Without it, a login saved on the machine wins
  over `AGNES_TOKEN`, and the artifact would belong to you instead of the
  service account.
- `read -rs` asks for the token without showing it or keeping it in your shell
  history; paste it and press Enter.
- `agnes auth whoami` must name the service account
  (`sales-report@service.local`) before you go on.

`agnes artifact create` prints `id=<artifact id>` and the reader link. Keep the
**id**: the scheduled job publishes to it. The reader link ends in a different
value, the share id; the CLI accepts either, but the API calls below need the
id.

Then share the artifact, still as the service account:

```bash
agnes artifact share <id> --user someone@example.com --level reader
agnes artifact share <id> --group <group-id> --level editor
```

To share with a group, the service account must be a member of it, so an admin
first adds it (`agnes admin group add-member <group-id>
sales-report@service.local`); otherwise the share is refused with
`group_not_shareable`. Sharing with named people needs no group. Giving the
team **Editor** lets people fix or roll back the report themselves (see
[Ownership and hand-over](#ownership-and-hand-over)).

## 3. Schedule the publish

Every run publishes a new version of the **same** artifact. Never run
`agnes artifact create` from the schedule: each create makes a new artifact
with a new link, and readers keep seeing the old one.

Each run does three things in this order:

1. Read the number of the newest version, the **base**.
2. Build the report.
3. Publish it against that base.

If any version was published after step 1, step 3 is refused with
"base_version v6 is no longer the latest: v7 was published meanwhile". That
keeps a slow or delayed run from replacing a newer report. When it happens,
start the whole run again, build included; never publish the same old file
against a newer base.

The scripts below need `jq`, and replace `./build-report.sh` with whatever
builds your `report.html`. They stop at the first failing step.

### With the agnes CLI

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${AGNES_SERVER:?}" "${AGNES_TOKEN:?}"
AGNES_CONFIG_DIR=$(mktemp -d) || exit 1
trap 'rm -rf "$AGNES_CONFIG_DIR"' EXIT
export AGNES_CONFIG_DIR AGNES_NO_UPDATE_CHECK=1
ARTIFACT_ID=your-artifact-id
base=$(agnes artifact versions "$ARTIFACT_ID" --json \
  | jq -e '[.data[] | select(.state == "live") | .number] | max')
./build-report.sh
agnes artifact update "$ARTIFACT_ID" --html report.html \
  --base-version "$base" --note "Scheduled run $(date -u +%Y-%m-%dT%H:%MZ)"
```

The CLI takes the server from `AGNES_SERVER` and the token from `AGNES_TOKEN`;
the empty `AGNES_CONFIG_DIR`, removed when the script ends, makes sure no
saved login is used instead.
`AGNES_NO_UPDATE_CHECK=1` keeps the job from trying to update the CLI itself.
Install the CLI on the machine or runner that runs the job, in the version your
instance serves.

### With curl only

For a runner without the CLI, two API calls do the same. It needs curl 7.76 or
newer. The token reaches `curl` through a file descriptor, never as a command
line argument:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${AGNES_SERVER:?}" "${AGNES_TOKEN:?}"
ARTIFACT_ID=your-artifact-id
auth() { printf 'Authorization: Bearer %s\n' "$AGNES_TOKEN"; }
curl -sS --fail-with-body -H @<(auth) -o versions.json \
  "$AGNES_SERVER/api/artifacts/$ARTIFACT_ID/versions" || { cat versions.json >&2; exit 1; }
base=$(jq -e '[.data[] | select(.state == "live") | .number] | max' versions.json)
./build-report.sh
jq -n --rawfile html report.html --argjson base "$base" \
  --arg note "Scheduled run $(date -u +%Y-%m-%dT%H:%MZ)" \
  '{html: $html, base_version: $base, note: $note}' > publish.json
curl -sS --fail-with-body -X POST -H @<(auth) -H "Content-Type: application/json" \
  --data-binary @publish.json "$AGNES_SERVER/api/artifacts/$ARTIFACT_ID/versions"
```

For a Markdown report send `markdown` instead of `html` (CLI: `--markdown
report.md`). An HTML report may also carry a Markdown companion for agents to
read (`markdown_source`, CLI `--markdown-source`); if you send one, rebuild it
with the report every time. On success the response carries the new version's
`number`, the unchanged reader `url` and `head_version`, the version readers now
see; on an error it prints the server's message.

### Run it from cron or a CI scheduler

Run only one copy of the job at a time. With cron on Linux, `flock` skips a run
while the previous one is still going; the token comes from a file only the
job's user can read:

```bash
15 6 * * * cd /opt/reports && AGNES_SERVER={{ server_url }} AGNES_TOKEN="$(cat /etc/agnes/sales-report.token)" flock -n /tmp/sales-report.lock ./publish.sh >> /var/log/sales-report.log 2>&1
```

A scheduled CI pipeline (GitHub Actions shown), with the token in the
repository's or organization's secrets. `concurrency` keeps two runs from
overlapping; this example uses the curl script, so add a step that installs the
CLI if your `publish.sh` uses it:

```yaml
on:
  schedule:
    - cron: "15 6 * * *"
concurrency: sales-report
jobs:
  publish:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: ./publish.sh
        env:
          AGNES_SERVER: {{ server_url }}
          AGNES_TOKEN: ${{ secrets.AGNES_REPORT_TOKEN }}
```

Let only this job publish to the artifact. If a run failed or timed out while
publishing, do not simply run it again: the version may have been published
before the connection broke. Check `agnes artifact versions <id>` first, and
look again a minute later if the newest version is not there yet.

## Keep the token safe

- Keep the token in the scheduler's secret store (CI secrets, a vault, a file
  readable only by the job's user) and hand it to the script as `AGNES_TOKEN`.
  Never write it into the script, the repository or the job's log, and do not
  turn on shell tracing (`set -x`) or verbose `curl` output in the job.
- Do not put the token on a command line, where other users of the machine
  can see it; the scripts above avoid that.
- One service account and one token per job, so each job can be traced and
  stopped on its own. A token without token scopes can do everything its
  account can, including what its groups are granted, not only this report:
  keep the account's grants small.
- If a token may have leaked, an admin revokes it (`agnes admin
  service-account revoke-token <token id>`) and mints a new one.

## Renew the token before it expires

When the token expires, the next run is refused with HTTP 401 and the report
stops updating. Readers keep seeing the last version. The CLI asks an admin
to mint a new service account token. The curl script prints "Token expired".

- Where service accounts for automations are on, admins get a **Service
  account token** item in Needs you before a service account's token expires,
  by default 14 days before, naming the account and the token.
- `agnes auth whoami`, run with the token, prints "valid until <date> (<n>
  days)". In the last 7 days the CLI also writes "token expires in <n> days —
  ask an admin to mint a new token for this service account (agnes admin
  service-account token <slug> --name <label>)" to the job's log, with the
  script above on every run. With less than a day left, both state the time
  in hours or minutes.
- To renew: an admin mints a new token for the same service account, the job
  owner replaces the secret, and once a run has published with the new token
  the admin revokes the old one. The artifact, its link and its history stay
  as they are.

## Ownership and hand-over

- **The service account owns the artifact.** The artifact is not tied to the
  admin who created the service account or minted its token: deactivating or
  removing that person does not stop the job, and the next run publishes as
  before.
- **People who maintain the report** should have **Editor** through a team
  group. They can then publish a fix, pin readers to an earlier version with
  `agnes artifact head <id> <n>` and back with `agnes artifact head <id>
  latest`, without the service account's token. Changing who it is shared with
  stays with the owner (the service account's token) or an admin.
- **Hand it over** by moving it to another owner with `agnes admin artifacts
  transfer <id> --to <user id>` (any admin can; where super admin mode is on, a
  super admin does this, except that any admin can hand over a deactivated
  person's artifact). Shares stay. The old service account stops being the owner and
  keeps only the access it is otherwise shared. To keep the job running under a
  new service account, move the artifact to that account and give the job its
  token.
- **Stop the job** by revoking its token or deactivating the service account
  (`agnes admin service-account deactivate <slug>`). A deactivated account's
  tokens are refused until an admin activates it again. The artifact and its
  link stay.

## Limits

An admin can change each of these under `artifacts.limits` in Instance
settings; the defaults are:

- **200 versions a day** per artifact for each publisher, counted per UTC day
  (`max_versions_per_day`). The service account is one publisher, so even an
  hourly job stays far inside it.
- **30 MiB** for a version's page, and separately for its Markdown companion
  (`max_html_bytes`).
- **9,999 live versions** per artifact (`max_live_versions`). Then a publish is
  refused until an Editor deletes old versions; nothing is deleted for you.

Two more things to know:

- **A pinned head stays pinned.** If an editor pinned readers to an earlier
  version, a scheduled publish still succeeds, but readers keep seeing the
  pinned version until someone runs `agnes artifact head <id> latest`. The
  response says so with `head_pinned: true`.
- **Live data.** This page is about static reports. An artifact whose numbers
  refresh from live data has its own rules for who may publish it; see [Live
  data](/documentation/artifacts#live-data).

## When a run fails

The table lists the API messages. For a credential refusal, the CLI also gives the recovery step.

| Status | Message | What to do |
|---|---|---|
| `401` | "Token expired" or "Token revoked" | Ask an admin to mint a new token and replace the secret |
| `401` | "Invalid or expired token" (`invalid_token`) | Check that the secret contains a complete token issued by this instance |
| `401` | "Account deactivated" | An admin activates the service account again; a new token alone does not help |
| `401` | "Token scope does not allow this request" | The token was minted with **Only read data**. Mint one without token scopes |
| `403` | "Editing content requires Editor access…" | The account can open the artifact but not edit it, often after a hand-over. Share Editor with it, or use the owner's token |
| `404` | `artifact_not_found` | The id is wrong (the share id from the link does not work with curl), or the account no longer has access |
| `409` | "base_version v… is no longer the latest…" | A version was published after the run read its base. Look at it, then start the run again |
| `409` | "this artifact already has … versions" | The version limit is reached. Delete old versions |
| `409` | "this artifact is in the bin" | Restore the artifact |
| `409` | "this artifact is final…" | On some instances a final artifact takes no new versions. Set its status back to draft |
| `413` | "… over the … byte limit" | The page or its Markdown companion is over the size limit. Make it smaller, or ask an admin to raise `max_html_bytes` |
| `429` | "daily version limit (200) reached for this artifact" | Publish less often, or ask an admin to raise the limit |
