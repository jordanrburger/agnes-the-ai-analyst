---
title: "Admin guide: tables the auto-draft sweep cannot read"
summary: Why the semantic auto-draft sweep skips some tables, and how to let it read them.
section: For admins
order: 40
audience: admin
requires: semantic_drafter_access
---

The semantic auto-draft sweep drafts a semantic model for each table no model
describes yet. It runs as the semantic drafter, a system identity that reads
only the tables in Data Packages granted to the `Semantic drafter` system
group. A table outside those packages is skipped, and its drafts never start.

## See which tables are skipped

- The [admin overview](/admin) counts them under **Needs fixing**.
- [Semantic layer](/admin/semantic-layer?tab=health), **Health** tab, lists
  them under **Tables the auto-draft sweep cannot read**, with the reason:
  - **Its Data Package is not granted to the drafter.** You can fix this here.
  - **It is in no Data Package.** Add it to one in
    [Data packages](/admin/data-packages) first.
- `agnes admin semantic coverage tables` marks the same tables.

Internal usage tables (`agnes_sessions` and the other `agnes_*` tables) are
never drafted and are not listed. Neither is a table with an access policy:
the drafter reads sample values to write a model everyone sees, and those
values could be ones some people cannot see. Write the model for such a table by hand.

## Let the drafter read a table

Choose **Let the drafter read it** and confirm. {{ brand }} grants the `Semantic
drafter` group the smallest Data Package that holds the table, so the drafter
can read every table in that package. The next sweep drafts the table, and
the draft waits for review like any other proposal. From the command line:
`agnes admin semantic coverage grant-drafter TABLE_ID…`.

The grant is recorded in the audit log and shows on the
[Access](/admin/access) page, where you can revoke it. Keep people out of the
`Semantic drafter` group: {{ brand }} refuses to grant it a package while anyone
else is a member.
