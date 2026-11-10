---
title: Publishing an artifact on a schedule
summary: Let a nightly job or a CI pipeline publish a new version of the same artifact under a service account, so the link never changes and nothing depends on one person.
section: Building with Agnes
order: 35
requires: artifacts
---

A report that a script rebuilds every night should not be published with a
person's token. When that person leaves, their token stops and so does the
report. Publish it as a **service account** instead: an account a program uses,
created by an admin, whose tokens keep working whoever comes and goes.

The job publishes a new **version** of one artifact on every run. The artifact
keeps its reader link, so everyone who has the link or a bookmark sees the
newest report as soon as it is published.

## Who does what

- **An admin** creates the service account and mints its token, once, and
  mints a new token before the old one expires.
- **The owner of the job** (a data engineer, a CI pipeline) keeps the token as
  a secret and runs the publish command on a schedule.
- **Readers** do nothing: they keep opening the same link.

## 1. The admin creates the service account and its token

[Admin guide: service accounts](/documentation/service-accounts) covers service
accounts in full. In short, from the CLI:

```bash
agnes admin service-account create "Daily sales report" --slug sales-report \
  --purpose "Publishes the daily sales report artifact"
agnes admin service-account token sales-report --name nightly-publish --ttl 365d --raw
```

- A service account needs **no grant to publish a static report**. Any active
  account may create an artifact, becomes its owner, and may publish new
  versions of what it owns or is an Editor of. Grant its group only what the
  job reads besides, such as a data package.
- Mint the token **without token scopes**. In the **Mint token** dialog untick
  **Only read data**; on the CLI leave out `--scope`. A `read:data` token reads
  data but cannot publish: every publish is refused with "Token scope does not
  allow this request".
- Set the lifetime with `--ttl` or the dialog's expiry: 90 days unless your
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
read -rs AGNES_TOKEN && export AGNES_TOKEN
agnes artifact create --html report.html --title "Daily sales report"
```

`read -rs` asks for the token without showing it or keeping it in your shell
history; paste it and press Enter. The command prints the reader link. The last
part of the link is the artifact's id: keep it, every scheduled run publishes
to it. Then share the artifact, still as the service account:

```bash
agnes artifact share <id> --user someone@example.com --level reader
agnes artifact share <id> --group <group-id> --level editor
```

A service account shares only with groups it is a member of, so an admin first
adds it to the team's group (`agnes admin group add-member <group-id>
sales-report@service.local`); otherwise the share is refused with
`group_not_shareable`. Sharing with named people needs no group. Giving the
team **Editor** lets people fix or roll back the report themselves (see
[Ownership and hand-over](#ownership-and-hand-over)).

## 3. Schedule the publish

Every run publishes a new version of the **same** artifact. Never run
`agnes artifact create` from the schedule: each create makes a new artifact
with a new link, and readers keep seeing the old one.

A new version names the newest version as its base, so the job reads that
number first. If another version was published in between, the publish is
refused with "base_version v6 is no longer the latest: v7 was published
meanwhile" instead of silently replacing it.

The examples need `jq`. Both stop with an error, and publish nothing, when a
step fails.

### With the agnes CLI

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${AGNES_SERVER:?}" "${AGNES_TOKEN:?}"
export AGNES_NO_UPDATE_CHECK=1
ARTIFACT_ID=your-artifact-id
latest=$(agnes artifact versions "$ARTIFACT_ID" --json \
  | jq -e '[.data[] | select(.state == "live") | .number] | max')
agnes artifact update "$ARTIFACT_ID" --html report.html \
  --base-version "$latest" --note "Scheduled run $(date -u +%Y-%m-%d)"
```

The CLI reads the token from `AGNES_TOKEN` and the server from `AGNES_SERVER`.
`AGNES_NO_UPDATE_CHECK=1` keeps a scheduled job from trying to update the CLI
itself; install the version your instance serves when you set up the runner.

### With curl only

For a runner without the CLI, two API calls do the same. The token goes to
`curl` through a file descriptor, so it never appears in the process list:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${AGNES_SERVER:?}" "${AGNES_TOKEN:?}"
ARTIFACT_ID=your-artifact-id
auth() { printf 'Authorization: Bearer %s\n' "$AGNES_TOKEN"; }
latest=$(curl -fsS -H @<(auth) "$AGNES_SERVER/api/artifacts/$ARTIFACT_ID/versions" \
  | jq -e '[.data[] | select(.state == "live") | .number] | max')
jq -n --rawfile html report.html --argjson base "$latest" \
  --arg note "Scheduled run $(date -u +%Y-%m-%d)" \
  '{html: $html, base_version: $base, note: $note}' \
| curl -fsS -X POST -H @<(auth) -H "Content-Type: application/json" \
  --data-binary @- "$AGNES_SERVER/api/artifacts/$ARTIFACT_ID/versions"
```

For a Markdown report send `markdown` instead of `html` (CLI: `--markdown
report.md`). An HTML report may also carry a Markdown companion for agents to
read (`markdown_source`, CLI `--markdown-source`); if you send one, rebuild it
with the report every time. The response carries the new version's `number`,
the unchanged reader `url` and `head_version`, the version readers now see.

### Run it from cron or a CI scheduler

Cron, with the token in a file only the job's user can read:

```bash
15 6 * * * AGNES_SERVER={{ server_url }} AGNES_TOKEN="$(cat /etc/agnes/sales-report.token)" /opt/reports/publish.sh >> /var/log/sales-report.log 2>&1
```

A scheduled CI pipeline (GitHub Actions shown), with the token in the
repository's or organization's secrets:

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
      - run: ./build-report.sh && ./publish.sh
        env:
          AGNES_SERVER: {{ server_url }}
          AGNES_TOKEN: ${{ secrets.AGNES_REPORT_TOKEN }}
```

Let only one job publish to an artifact, and never two runs at once
(`concurrency` above does that in GitHub Actions). If a run is refused with "no
longer the latest", look at what was published in between before running it
again: a delayed run must not replace a newer report. If a run timed out after
sending the publish, check `agnes artifact versions <id>` before running it
again; the version may already be there.

## Keep the token safe

- Keep the token in the scheduler's secret store (CI secrets, a vault, a file
  readable only by the job's user) and hand it to the script as `AGNES_TOKEN`.
  Never write it into the script, the repository or the job's log, and do not
  turn on shell tracing (`set -x`) or verbose `curl` output in the job.
- Do not put the token on a command line, where other users of the machine
  can see it; the examples above avoid that.
- One service account and one token per job. A leaked token then reaches only
  that job's artifacts, and the audit trail names the job.
- If a token may have leaked, an admin revokes it (`agnes admin
  service-account revoke-token <token id>`) and mints a new one.

## Renew the token before it expires

When the token expires, the next run is refused as not authenticated (`401`)
and the report stops updating. Readers keep seeing the last version.

- Where service accounts for automations are on, every admin gets a **Service
  account token** item in Needs you 14 days before a service account's token
  expires, naming the account and the token.
- `agnes auth whoami`, run with the token, prints "valid until <date> (<n>
  days)". In the last days the CLI also writes "token expires in <n> days —
  run `agnes auth login` to renew" to the job's log. A service account cannot
  sign in: renew it as below instead.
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
  latest`, and change the sharing, without the service account's token.
- **Hand it over** by moving it to another owner with `agnes admin artifacts
  transfer <id> --to <user id>` (where super admin mode is on, a super admin
  does this). Shares stay; the old service account loses access unless it is
  shared on the artifact. To keep the job running under a new service account,
  move the artifact to that account and give the job its token.
- **Stop the job** by revoking its token or deactivating the service account
  (`agnes admin service-account deactivate <slug>`). A deactivated account's
  tokens stop at once, until an admin activates it again. The artifact and its
  link stay.

## Limits

- **200 versions a day** per artifact for each publisher, counted per UTC day.
  The service account is one publisher, so an hourly job stays far inside it.
  The next publish that day is refused with "daily version limit (200) reached
  for this artifact"; an admin can raise `artifacts.limits.max_versions_per_day`
  in Instance settings.
- **Size.** A version's page may be up to 30 MB.
- **History.** An artifact keeps up to 9,999 versions. Then a publish is refused
  until someone deletes old versions; nothing is deleted for you.
- **A pinned head stays pinned.** If an editor pinned readers to an earlier
  version, a scheduled publish still succeeds, but readers keep seeing the
  pinned version until someone runs `agnes artifact head <id> latest`. The
  response says so with `head_pinned: true`.
- **Live data.** This page is about static reports. An artifact whose numbers
  refresh from live data has its own rules for who may publish it; see [Live
  data](/documentation/artifacts#live-data).

## When a run fails

| Status | What the job prints | What to do |
|---|---|---|
| `401` | Not authenticated | The token expired or was revoked, or the service account was deactivated. An admin mints a new token; replace the secret |
| `403` | "Token scope does not allow this request" | The token was minted with **Only read data**. Mint one without token scopes |
| `403` | "Editing content requires Editor access…" | The account is neither the owner nor an Editor, often after a hand-over. Use the owning account's token, or share Editor with it |
| `404` | `artifact_not_found` | Wrong id, the artifact moved to another owner, or it is in trash |
| `409` | "base_version v… is no longer the latest…" | A version was published in between. Check it, then run again |
| `409` | "this artifact already has … versions" | The history is full. Delete old versions |
| `409` | "this artifact is final…" | Someone marked it final. Set its status back to draft |
| `413` | Too large | The page is over the size limit |
| `429` | "daily version limit (200) reached for this artifact" | Publish less often, or ask an admin to raise the limit |
