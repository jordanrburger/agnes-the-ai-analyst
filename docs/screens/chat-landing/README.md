# Chat landing — the state matrix, rendered

Review evidence for the chat landing redesign (PR #2389). Every file is a
capture of the real page on a seeded local instance, one per cell of the
state matrix, and each one was taken by a harness that reads the page's own
`data-landing-state` / `data-landing-role` and the selected agent's `state`
and refuses to save a capture that disagrees with the cell it claims to be.
The PR body has the matrix and links each cell here.

Naming: `<audience>-<cell>-<name>`. The audiences are the three the page
resolves (`_chat_landing_role`): `admin` (instance admin), `owner` (a
non-admin who owns agents), `user` (owns none). `x`-numbered files are the
per-agent states and the two behaviours — the switcher open, and a clicked
suggestion that could not start a conversation.

These are review artefacts, not documentation. Delete the directory once the
PR is merged if you would rather not carry them.
