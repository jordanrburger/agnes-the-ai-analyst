---
title: "Admin guide: handing over a leaver's artifacts"
summary: Move the artifacts a deactivated person owns to someone else, and what stays the same and what needs setting up again.
section: For admins
order: 35
audience: admin
requires: artifacts
---

When a person is deactivated, the artifacts they own stay theirs. Nobody can
change who an artifact is shared with until it has an active owner, a page
whose live data ran as that person stops showing data, and the artifact's
webhooks send no notices. An admin does an
**artifact handover**: the artifacts move to another active person.

## In the web app

Open **People**, then the **Artifact handover** tab (`/admin/artifact-handover`).
It lists deactivated people who still own artifacts and how many. Open a person
to see their artifacts, what a move changes for each, and whether anything holds
it back. Pick the new owner (an active person), then **Hand over all** or tick
artifacts and **Hand over selected**. Before you confirm, the dialog lists what
will change across everything the person owns, not only the rows shown: live
data, shared data whose backing account is inactive, per-reader data held until
an approved author publishes a new version, workflows that will be paused,
cleared expiry reminders, ended agent content grants and Home pins losing their
owner-only data. The result lists every artifact as moved, already owned,
skipped or failed with the reason, and how many the person still owns; if the
server stops early the dialog continues on its own, and **Back to the
artifacts** lets you run the rest again.

A protected account's row is marked "Super admin only" and has no action. An
artifact you cannot read shows as "Private artifact". **Find a person** opens
the same dialog for anyone, active or not.

When you deactivate someone on **People**, the dialog shows how many artifacts
they own (or says it could not check, never zero). After deactivating, it offers
**Hand over N artifacts to…** straight away. The single transfer on an artifact's
own page warns about live data before you confirm.

## Find the artifacts

```bash
agnes admin artifacts deactivated-owners
agnes admin artifacts owned-by <person>
```

`deactivated-owners` lists deactivated people who still own at least one
artifact and how many (trashed artifacts are not counted). `owned-by` lists one
person's artifacts with the warnings below. With super admin mode on, a content admin sees a deactivated person's artifacts in full and can hand them over, to anyone including themselves; for a person who is still active the artifacts they cannot read are listed by id only, without title, status or warnings, and only a super admin can hand them over. A person who holds the super admin
or an internal-data right is a protected account: when super admin mode is on,
only a super admin can move their artifacts.

## Move them

```bash
agnes admin artifacts reassign --from <person> --to <new owner>
agnes admin artifacts reassign --from <person> --to <new owner> --artifact <id> --artifact <id>
agnes admin deactivate <person> --reassign-artifacts-to <new owner>
```

The new owner must be an active account. With `--reassign-artifacts-to` the new
owner is checked first, so a misspelled address deactivates nobody. Artifacts
move one at a time and the result is listed per artifact: `moved`,
`already_owned` (the new owner had it already, nothing was written),
`owner_changed` (someone else moved it first), `trashed`, `forbidden`,
`failed` with the reason, or `new_owner_inactive`. The command exits with an
error when anything failed or is still owned by the person; run it again and
the artifacts that moved are reported as `already_owned`. Any admin can do
this; an agent credential cannot. Run from a chat, a batch can wait for you on
a card: the command then stops, says so, and continues where it left off when
you run it again after choosing **Run it**.

## What stays and what needs setting up again

- **Sharing stays.** Everyone the artifact is shared with keeps their access,
  except the new owner's own direct share, which ownership replaces.
- **Live data is not switched.** The data identity and the version stay as they
  are, so moving an artifact never widens what the page reads. Where the
  identity is inactive, or the author of the current version is no longer an
  approved live-data author, the data stays held until an Editor picks an active
  account in data settings, or an approved author publishes a new version.
- **A shared-data artifact can be refused** when its backing account does not
  cover everyone it would reach under the new owner. That artifact reports
  `failed` with the gap and the rest continue.
- **Workflows are paused:** open approvals and tasks are voided, consents lapse,
  deputies are removed, and the webhook and trigger configuration is dropped.
- **The expiry reminder agent is cleared** and agent content grants the old
  owner gave stop applying until the new owner grants them again.
- **Personal Home pins** may lose their owner-only data.
- **Watches stay with the person who set them up.** A Space's members are still
  checked one by one against what the new owner can open.

Each artifact result carries these as `warnings`, so you can read what changed.
The change is recorded in the audit log, one entry per moved artifact plus one
summary; the log is written on a best-effort basis.

## Tips

- A request moves up to 100 artifacts and stops starting new ones after
  `artifacts.handover.request_budget_s` seconds (20 by default; an admin can
  change it in server configuration). The command continues on its own.
- To move only some artifacts, name them with `--artifact`.
