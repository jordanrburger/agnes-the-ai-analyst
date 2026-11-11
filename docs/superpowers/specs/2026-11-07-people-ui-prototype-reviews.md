# People section: two reviews of the clickable prototype, and what changed

**Date:** 2026-11-07. **Owner:** Zdeněk Šrotýř. **Refs:** the [organizational-structure research and plan](2026-11-06-organizational-structure-research-and-plan.md) (§3.2 links the canvas), the canvas [Agnes People section](https://claude.ai/artifact/J3yddPWiFd3yMmQYnkMM57) (board 8 is the prototype; boards 1 to 7 are the first draft).

The owner asked for two independent reviews of the prototype: one from the viewpoint of modern, simple UX, one on usability, whether it would function against Agnes's real model, and whether it feels a step ahead. Both reviewers read the prototype's source, the static boards, the plan, the UX principles and the frontend decisions; neither could render the page. Line numbers in the reviews refer to the first version of the prototype.

## What changed in the prototype (v2) because of them

- People table: three columns (Person, Unit, Reports to); a responsibility that matches the search is highlighted and that person ranks first; an agent count shows only above zero; the whole row opens the card.
- Agents are no longer a view tab (D22): a toolbar toggle mixes them into the same table, with the Agent badge and the accountable person in the Reports-to column.
- Display button, the footer sentence and the explanatory paragraphs on Units, Agent and the tree are gone; one sentence per page in the subtitle.
- Settled rows carry no mark; the only words are "Needs you", "Needs ‹first name›" on other people's agents, and "Draft". Admin On/Off marks and the Switches card are gone.
- Agent page: Accountable person, Backup and, only when there is one, "Under ‹parent agent›"; never "Reports to". The unit an agent leads and the agents under it are one section. Escalation reads owner, then backup, then the owner's manager.
- Person page: facts hold Unit, Email, Source and the backup for the person's agents; the Escalation fact, the Title fact and the "Owns N agents" chip are gone; "Ask ‹agent›" shows only for an agent shared with a group, otherwise "Message"; private agents of another person appear only as a count; help shows as one meta item and the count changes when a record is confirmed.
- Tree: no legend and no repeated "answers:" line under each agent; expand and collapse work on the first click.
- Inbox screen: the Help Record confirmation (Yes, No, hide) with a line on what others now see, and the agent question with the note that it moves to the backup if unanswered.
- Admin: Review opens the correction reports with the current value and its source, the proposed value and the reporter's note, Apply as an admin edit or Decline per report; the transfer dialog says each agent is transferred on its own and what is revoked; dismiss works on notices; the unmatched people stay on the HR-export row.
- Counts are consistent: drafts are never counted as agents; unit counts walk the unit tree instead of matching names.

## Left for the owner to decide

- The "Also owns in Agnes" chips stayed (the UX review would cut them); a page-sized empty state for an instance with no directory yet is in the plan (§3.2) but not in the prototype.
- The future review's three proposals (ask instead of search, escalation that acts, confirmed help proposing a Job Description line) are not in the prototype; they are candidates for the plan's slices S3 and S5.
- "Assumed but not built yet" (future review, part B) is the honest list of what the slices must add to the model: a parent agent and a backup on `agents`, units as records, per-field source precedence, Job Description tables, correction reports, directory sync, a people search route, orphan detection, Help Records.

---

# Review 1 · modern, simple UX


From the markup and handlers of `Prototype.dc.html`, the seven artboards and `canvas.json`, against the spec, the UX principles and D22, D30–D34, D42, D61–D63.

## What works well

- Search first, chart second (L7): the home is a search box and a person card; Units and the tree are views over the same data.
- An agent is always drawn as an agent: avatar, Agent badge, accountable person, backup, escalation in words (§1.5).
- Admin → Directory puts its actionable items in one `Note` list with one fix each (D62); the transfer dialog names what is kept and lost.

## Findings, ranked

1. **Blocking · People index · "Agents" view.** The view swaps the whole table for another. D22: view tabs pick places, never kinds; agents already have `/agents`. Fix: remove the view; agents stay a count on people rows and a section on the card.

2. **Blocking · Agent page "Reports to" card; Agents table "Reports to" column; "reports to Refund monitor" rows.** D3 and §1.5 say an agent never has a manager, yet the UI says "Reports to Tomáš Novák (a person)" next to "Accountable person Tomáš Novák": one name twice, in the forbidden word (one-meaning-one-word, rule 17). Fix: drop the card when the parent is the accountable person; for a parent agent write "Under Refund monitor".

3. **Should fix · People index · four control rows before data.** Section tabs (a "People" tab under a "People" title), a tab-like row of views, the toolbar, the applied-filter line, a footer explanation. Fix: rename the first section tab "Everyone", drop the "Everyone" view, remove Display (nothing to arrange yet) and the footer.

4. **Should fix · People table · density.** Five columns, 860px minimum, chips with "+2", "no agents" on every row (exceptions-carry-marks). Fix: three columns, Person (title and two responsibilities as the sub line), Unit, Reports to; an agent count only above zero.

5. **Should fix · People index · no "nothing here yet" state.** Before any import every account lists as "Not in the directory", unexplained; §3.2 promises an empty state and empty-state-next-step / D63 require one. Fix: page-sized state "Nobody is in the directory yet — an admin imports an HR export or connects Entra ID", with Import for admins.

6. **Should fix · Person page · each fact said three times (D31).** Title in meta and facts; manager in meta, Team and the Escalation fact; "leads 3 agents" in meta, a chip and the Agents section. Fix: facts hold Unit, Email, Source only; delete the Escalation fact and the chip.

7. **Should fix · every screen · explanatory prose in sections.** "A person is never a member of an agent-led unit…" appears on Units, Agent, the tree and Components; the Help Records privacy rule is a paragraph on every card. D62: an explanation lives once, in the subtitle or help. Fix: one sentence per page in the subtitle; section labels get a help tooltip.

8. **Should fix · all lists · status marks.** Green "Ready" on every settled agent row (exceptions-carry-marks, D32 `quiet`); one state in four spellings ("Needs you", "needs you", "1 needs you", "asked Tomáš"); "On"/"Off" as green and grey marks (D61). Fix: settled rows carry nothing; the words are "Needs you" and "Draft", each said once.

9. **Should fix · People table and sections · a-clickable-row-is-a-row.** The whole row highlights on hover but only the name cell opens. Rows elsewhere are `<button class="row">` or hand-styled anchors (D34). Fix: `IndexBody onRowActivate` for the table, `ListRow` for sections.

10. **Should fix · Reporting lines · legend and redundancy.** Cards differ by tint and dashed border, so a legend must decode them (D42: colour never carries meaning alone), and each agent card repeats "answers: Tomáš Novák" right under Tomáš's card. Fix: remove the legend and the "answers:" line in the tree; an agent card is avatar, name, Agent badge, and a mark only when it needs you.

11. **Nice to have · Agent, Units, Admin · one concept, three names; jargon.** "Department it leads" / "Agent-led unit" / "runs the Refunds desk"; "Answers for" means responsibilities on a person row and the owner on an agent row; Admin shows `record_help`, `directory_sync`, a CLI command and a Switches card duplicating Instance settings. Fix: "Unit it leads" everywhere, "Accountable person" for the agent column; drop the code names and the Switches card.

12. **Nice to have · Person page · Help Records.** A 20px number in a grey box reads as a KPI tile; the confirmation card has two homes (another person's page and Inbox); when counts are off, a settings sentence fills the slot. Fix: one meta item "Helped 14 people in 90 days", confirmation in Inbox only, section hidden when counts are off.

## Verdict

The bones are modern: search first, one card per person, agents as tools under a named person. The execution is a spec rendered to HTML: every rule became a sentence on a page, every fact appears wherever it fits, and the index is a five-column table behind four rows of controls. A business user gets the "who" in ten seconds; the rest sits under chips, repeated meta lines and green Ready marks. Cut the Agents view, Display, the tree legend, the Title and Escalation facts, the "Also owns" chips, the Reports-to card on agents, the Switches card, Ready on settled rows and all but one explanatory sentence per page. What remains — search, a three-column table, a card with lead, Answers for, Team and Agents, Units and the tree — is the simple product the research argues for.

---

# Review 2 · usable, functional, from the future


Sources: `Prototype.dc.html` (P), the static boards, the 2026-11-06 spec, the real model.

## A. Usability

1. **Flow 1 — whom to ask about refunds.** Searching `refund` matches four people (P l.895) but rows show two chips and "+N", never the matching line, so the user opens four cards to learn Tomáš *decides* exceptions and Alena only *books*. Should fix. Fix: a search that hits a Responsibility shows that line highlighted and ranks that person first (the hack's `matched_words`).
2. **Flow 1/2 — "Ask Tomáš's agent"** (l.311) opens `owned[0]` (l.809): the Refund monitor, a reconciliation job; on Lucie it opens Pipeline sentinel. Should fix. Fix: show "Ask" only for a shareable Personal agent (spec §3.2); otherwise "Message".
3. **Flow 2 — someone else's card.** Every viewer sees "Needs you" on Tomáš's agents (agentView, l.757); it needs Tomáš. The backup, the one fact a colleague needs when Tomáš is away, appears nowhere on the person page. Should fix. Fix: non-owners see a quiet mark or "Needs Tomáš"; Facts gain "Backup for his agents: Petra".
4. **Flow 3 — agent-led unit.** "Agents under it" and "Department it leads" list the same `a.kids` twice (l.486–503); the header says "leads 3 agents" (drafts counted), the board "2". The reader cannot tell what the unit adds. Should fix. Fix: one section, one sentence on what a unit adds, or defer units until they hold something a parent link cannot.
5. **Flow 4 — correction report.** "Review" (l.953) resolves the queue and toasts; no screen shows field, current value, source, proposed value or Apply/Decline. Blocking. Fix: Review opens a side panel with those five things; Inbox tells the reporter.
6. **Flow 5 — Help Record.** The card sits on the *helper's* public page (l.368), found only by visiting Tomáš; "Not really" vs "Hide" is unexplained; after "Yes" the count stays 14. Should fix. Fix: one Inbox card (as the Components board draws), Yes / No and a × that hides, then a line saying what others now see.

## B. Logic and feasibility

1. **Two clicks to expand** — `treeNode` defaults an unlisted person to collapsed (l.861), `flipTree` treats undefined as open and flips to `false` (l.882). Fix: one `st[key] ?? defaultFor(kind)` in both.
2. **Counts** — Controlling: board "4 agents", `unitView` 5 (l.825); the tree count uses `indexOf(x.name)` on the path string (l.910), so "Tax" counts "Taxonomy". Fix: compare `unit_path` prefixes as `resolve._candidates` does; decide once whether drafts count.
3. **Viewer hard-coded** — `ownerPossessive: owner.id === 'tomas' ? 'Yours'` (l.763), "Needs you" for all. Fix: `agentStatus`, owner-gated (D31/D32).
4. **Help state** is one global string (l.729; `hasMyRecord: p.id === 'tomas'`, l.803); confirming never changes `helped`. Fix: rows {helper, receiver, what, state}; counts derived.
5. **Admin notice** — × is `noop` on all items; "14 people have no account" has no admin action (D62); `sendCorrection` reopens Radek's resolved item (l.963, count l.915). Fix: items keyed with state; the unmatched count stays in the HR-export row where it already is.
6. **Transfer dialog vs route** — one click moves three agents; the route is per agent (`app/api/admin_agents.py:326`), also removes webhooks and re-attributes scope rows (the dialog omits both), and "confirm scope before its next run" exists nowhere. Fix: loop the route with per-agent results, name what is removed, drop or design the pause.
7. **"Hands work back here, never further down"** (l.490), "escalation → Jana" (l.771) — Handoff only refuses a handoff from a handoff session (`src/agent_handoffs/service.py:270`), no direction; an agent asks only Agent Contacts the owner named, so Jana is reachable by nobody. Fix: a parent check in handoff or softer copy; escalation reads "Tomáš, then Petra".
8. **Sharing and kinds** — "Shared with Finance" treats a Unit as a group; grants go to groups and units grant nothing (glossary, D9). "Only Tomáš" agents are listed to everyone (spec §3.4 says shareable only). "Agents" as a view tab is a kind, not a place (D22). Fix: list group-granted agents, say "the Finance group", make Agents a filter.

**Assumed but not built:** `agents.parent_agent_id` (same owner, no cycles) and `agents.backup_user_id` — two migrations plus builder fields; units as records with id, lead and kind — a unit is a string in `unit_path`, and an agent-led unit with no people cannot exist in `resolve.unit`; per-field precedence `admin > import > sync` — `user_org_attributes.email` is the PK, one source per person, so "higher wins on a field" needs a merge layer; Job Description/Responsibility tables (hack branch only); correction reports (table, queue, Inbox); directory sync (Group Sources read no manager/title); a `/api/directory/people?q=` listing (today `/person?email`, `/unit?name`); orphan detection (`users.deactivated_at` × `agents.owner_user_id`) with bulk transfer; Help Records (#5016 evidence, `record_help`, rate limit, opt-outs); switches `people`, `directory_sync`, `capabilities`.

## C. From the future?

People, Units, Reporting lines and Sources are a good directory and nothing more: Slack Atlas with an "Answers for" column. Genuinely new: the agent under an accountable person with backup and a visible escalation path, the Help Record as a confirmed trace of help, and search over declared Responsibilities. What still feels old is that the human does the asking: the page answers "who" with a table and leaves "so what now" to the reader.

1. **Ask, not search.** The search box takes a question ("who should I ask about refunds over 10 000?") and the chat answers from `directory_search`: one person, the Responsibility line that matched, their confirmed Help Records on the topic, their backup, and "Draft the message". The table stays below for scanning.
2. **Escalation that acts.** The backup becomes a derived Agent Contact, and an Agent Question unanswered after one working day (the existing reminder/expiry) moves to the backup; the card reads "asked Tomáš · goes to Petra tomorrow 09:00". The label on every agent becomes a promise Agnes keeps.
3. **Help teaches the Job Description.** When confirmed Help Records cluster on a topic no Responsibility covers, the person's own card proposes the line ("Add 'refunds by country'?", one click, saved-and-proposed). Declared and inferred stay apart (L3), but the inferred feeds the declared, so a Job Description stays true without anyone remembering to edit it.
