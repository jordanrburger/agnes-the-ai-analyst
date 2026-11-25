# Temporary role members

Some test scenarios need a role member only while they run, for example a group or a
guest user that the sync must leave out. These members are not in the spec: they are
added right before the scenario and removed right after it. While they are in place,
`verify.py` reports the role as different from the spec; after `remove` it passes again.

`scripts/temp-members.sh` does it:

- `add`: if `GUEST_EMAIL` is set, invites a guest (Graph `invitations`,
  `sendInvitationMessage: false`, display name `GUEST_NAME`) and records its object id
  in `PBI_HOME/temp-guest-<name>.json`; then adds `GROUP` and the guest to `ROLE` of
  `MODEL` on the model's Security page (`role-member.cdp`, admin browser).
- `remove`: takes them out of the role on the same page; for a guest, deletes the user,
  purges it from the recycle bin and checks that it is gone from both.
- `status`: lists the role's members as the scanner returns them (read-only).

Each change step first checks that the m365 CLI is on `TENANT_ID` and adds a row to
`PBI_HOME/TENANT_CHANGES.md`. The admin browser must be running
(`M365_PROFILE=<admin profile> $SP/browser.sh`, port 9333).

A guest that never redeems its invitation is still a `userType=Guest` user with an
`#EXT#` UPN, which is what the sync sees. It never signs in.

## Scenario S14 of the dev rehearsal test plan

A group and a guest in a role. Run `add` when the rehearsal session says S14 starts,
and `remove` when it says S14 is done:

```bash
MODEL=pbi-accruals ROLE="Accruals Acme" GROUP=pbi-finance-readers \
  GUEST_EMAIL=<invited address> GUEST_NAME=s14-guest WHY="S14 dev rehearsal" \
  M365_PROFILE=<admin profile> $S/temp-members.sh add
```

The rehearsal expects the sync to leave the guest out (problem
`role_member_left_out`, reason guest, object id only, no address in the output), keep
the role for its other members, and give no persona more rows than Power BI does.
