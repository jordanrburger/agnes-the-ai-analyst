# States behind a click

Some controls appear only with certain data: a person's unpublished work, a
long name or a count over 99. Without that data neither the builder nor the
reviewer ever sees them. A broken "N unpublished" popover reached production
that way (PR #7543, fixed in #8935). This page lists what the demo world makes
visible and what it does not.

Commands run from the repository root, with `S=.claude/skills/verify-agnes-app/scripts`.
Ids differ per instance: take an artifact's id from `GET /api/artifacts?limit=50`
(its `title`). `look.sh` defaults to every width and both themes; add
`--widths 1440,375` to cut it down.

## States this world makes visible

| State | Where | How to reach it with `look.sh` |
|---|---|---|
| "3 unpublished" button with its popover: a never-published draft, unpublished changes to an HTML artifact, unpublished changes to an artifact with a 98-character title | Artifacts list, new look | `$S/look.sh '/artifacts?look=next' --click '3 unpublished' --wait 'Only you see them'` |
| The same three as the "Unpublished changes" section above the list | Artifacts list, today's look | `$S/look.sh /artifacts --click 'Show unpublished changes'` |
| Lost-access row ("Working copy of an artifact you can no longer open", Discard only) | Artifacts list, new look | Simulated: `$S/scenario.sh use artifacts-unpublished-access-lost`, then `$S/look.sh '/artifacts?look=next' --click '1 unpublished'`; `$S/scenario.sh clear` afterwards |
| "Unpublished changes" mark on a row or card | Artifacts list | `$S/look.sh '/artifacts?view=list'`: `Regional stock levels` and the long-title artifact |
| A 98-character title: list card, row, detail header | Artifacts list and detail | `$S/look.sh '/artifacts?view=list'`; `$S/look.sh /artifacts/<id of "Lindenbrook Outdoor winter clearance…">` |
| Unpublished changes on the detail page: "Unpublished changes", **Publish v2**, **Discard**, the change bar ("1 change", **Readers' version**) | Artifact detail | `$S/look.sh /artifacts/<id of "Regional stock levels">` (HTML) or `/artifacts/<id of the long-title artifact>` (Markdown) |
| "+1" tag chip (three tags) | Artifacts list | `$S/look.sh '/artifacts?view=list'`, the long-title row |
| Comment count on a row | Artifacts list | `$S/look.sh '/artifacts?view=list'`: `Q3 revenue review` |
| Agent with a long name | Agents list and panel | `$S/look.sh /agents`; `$S/look.sh '/agents?open=regional-stock-reconciler'` |
| Needs you, failed, running too long | Agents list and panel | See [journeys.md](journeys.md) |
| Pinned view and pinned mark | Chats, left rail | `$S/look.sh /chats --click Pinned` |
| Deactivated person (dimmed row, "Deactivated" date, switch off); "Never pulled" | Admin › Users | `$S/look.sh /admin/users`: Rosa Feld; every active person has packages and no pull |
| "Updates 99+", 50 rows and **Load more** | Inbox | `$S/seed-demo.sh --many inbox` (120 updates), then `$S/look.sh '/inbox?tab=updates'`; `$S/seed-demo.sh --remove-many inbox` takes them off |
| Over 50 artifacts: "Loaded 50 of …", rows drawn in steps | Artifacts list | `$S/seed-demo.sh --many artifacts`, then `$S/look.sh /artifacts` |
| Over 50 runs, 24 more agents | Agents list and panel | `$S/seed-demo.sh --many agents`, then `$S/look.sh '/agents?open=kpi-digest-many'` |

With the switches the seed turns on, every artifact page asks
`GET /api/artifacts/<id>/working-copy` and gets `404` when the admin has no
working copy of it. `look.sh` lists that line under failed requests and console
errors; it is the API's answer for "no working copy", not a defect.

## Not covered

What the world does not make visible yet, and why. Each one is reachable in
the product; seeding it costs more than a call or two.

| Screen | State | Why it is not seeded |
|---|---|---|
| Artifacts list | Lost-access row through the real API | The admin reaches every artifact, and purging one turns its working copy into a plain never-published draft. Only a non-admin who loses a grant shows it; in dev mode the API acts only as the admin. The scenario above shows it simulated |
| Artifacts list | "Link expires in N d", "Link expired", "Password protected", "Live data", "Service app" marks | Need a share link with an expiry or password, live-data settings with an approved author, or a hosted app |
| Artifacts list | Artifact in three or more Spaces ("In A and N more spaces") | Needs two more Spaces |
| Artifact detail | Access request banner (**Approve**, **Decline**) | A request comes from another person; dev mode acts only as the admin |
| Artifact detail | Validity ending or expired, data check warnings | Need `expires_at` and live-data checks |
| Agents list | "2 need you" on one agent, "Failed · Running", "Draft", "Unavailable", "Paused" group, share pending or declined mark | Need two open questions on one agent, a draft or paused agent, or a share to a group that is pending or declined |
| Agents panel | More than six items of one kind in Works with ("+N") | Needs seven connections, tables or artifacts granted to one agent |
| Agents rail | "9+" agents badge | Needs ten agents needing attention |
| Inbox | "99+ need you", backlog row ("N older …") | Need over 99 items that ask the admin to act, or an admin-queue backlog |
| Chat | Answer table over 8 rows ("Show all N rows"), more than 5 documents found, 3 or more artifacts in a conversation | The stored chats hold Markdown, not the tool results these come from |
| Chats | Agent column and agent filter in the new look | Need conversations with two or more agents |
| People | "Load more" over 50 people, reporting lines, "Show N direct reports", group names "and N more" | Need more than 50 people or a directory import, which is out of this world's scope |
| Admin › Users | "100 people of N", "No data access", "No pull in over 7 days", SSO user menu | Need more than 100 users, a person without the package Everyone reaches, a CLI pull, or an SSO sign-in |
