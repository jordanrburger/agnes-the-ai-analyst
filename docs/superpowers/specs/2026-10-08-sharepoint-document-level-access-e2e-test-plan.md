# SharePoint document-level access (TEAG-90): acceptance test plan for per-document permissions

Owner: Tomáš Fejfar · Status: Run A done; Run B waits for the build · Version 5 · Updated: 2026-10-12 · Evidence as of: 2026-10-10

Validate that each Agnes user sees, on every surface, only the SharePoint content they can open in SharePoint, and that a user without access learns nothing, not even that an entity exists (O1(b), decided 2026-10-10). The exceptions are the ones tables have today, kept on purpose (N3–N8, decided 2026-10-11): an Agnes admin's browser session reads everything, schedules and triggers read as the agent owner, and a Slack channel answer, built with the access of the person who mentioned the bot, is posted for the whole channel. Run A ran on today's `main` on 2026-10-10; Run B runs the new build. Run B passes when all 29 P1 scenarios pass, at least 10 of 11 P2 pass, and no high-severity defect is open.

<!-- cs:changes -->
## What changed

Since version 4: N4 re-decided (A) on 2026-10-12: every Slack channel, bound to an agent or not, runs as the person who mentioned the bot and posts in the thread, as for tables; there is no hold (H2 dropped). S20 rewritten. Counts unchanged.

Since version 3: O4 decided (b) on 2026-10-12: Folder Reindex may be started only by a caller who can open the folder in SharePoint. New F12 (a reader of one file in a folder, who cannot open the folder, is refused). P1 28 → 29.

Since version 2: N1–N9 decided on 2026-10-11 with one rule, SharePoint behaves as tables do today (design §0.1). S08 now expects an admin's browser session to read everything and a `surface=stack` PAT to be filtered (N5); S20 splits channels bound to an agent (public answer as the owner, N4) from unbound ones (held answer, H2); S24 no longer expects old turns to be dropped (N7); F11 checks that a schedule reads as the agent owner (N3); S27 also expects the redeemed-link count and log line (N1); new S28 (an entry Agnes cannot expand grants nobody, counted and logged, N9) and S29 (memory auto-apply waits for the manifest, N6). Run A's S08 result is now the intended behaviour. P1 27 → 28, P2 10 → 11.

Since version 1 (2026-10-08): O1 decided (b), so S01 and S02 expect no entity; Run A ran and its results replace the expected-differences note; fixture and personas now exist on `mirror-a`; new scenarios S25 (site-group membership), S26 (deletion of one of several sources) and S27 (redeemed organization link); P1 25 → 27, P2 9 → 10.

<!-- cs:objective -->
## Objective

For the tester of the access acceptance run and the engineer who builds the v5 design; terms as in GLOSSARY.md and the design (`docs/superpowers/specs/2026-09-30-sharepoint-document-level-access-design.md`, v7).

The result decides whether TEAG-314 ("Test what users without SharePoint access see"), reworded to "the entity is not found", passes here and then on the customer's instance, which closes TEAG-90 ("Role-based access to documents and data"). Each slice of the implementation plan runs the scenarios it names.

In scope: the per-document read predicate on every surface of design §4; the negative test of TEAG-314; revocation timing (§5.5); the staleness limit; Folder Reindex (#3622) under per-document access; shared agents, delegation and Slack channels.

Out of scope: Snowflake access (TEAG-89, canceled); Conditional Access (D15 residual); restricted site access and discovery (no licence; a gap); scale (see the validation report); offline laptop copies (D7 residual).

<!-- cs:setup -->
## Test environment

Every item must be true before S01. "Real" means the real component, "simulated" means a stand-in.

| Item | Run A (provisional) | Run B (target) |
|---|---|---|
| Agnes build | `main` at `e9492a3dcf` (done 2026-10-10) | the build of the implementation plan, `sharepoint.read_model: document`; record the SHA |
| App state | Postgres at Alembic head (real) | same |
| Worker | `AGNES_WORKER_LANES=heavy,light,extraction` (real) | same, plus the `sp-delta`, `sp-acl-walk`, `sp-acl-refresh` and `sp-membership-refresh` kinds |
| Settings | `sharepoint.enabled`, `graph.enabled`, `extraction.facts.enabled` all `true` | plus the `sharepoint.access` section (`max_age_hours: 24`, defaults otherwise) |
| Permissions | folder scopes `A/`, `B/`, `C/`, each its own collection, `access_mode: manual`, Agnes groups granted to match the readers (simulated; mirrored mode empties a scope, confirmed live) | read from SharePoint by the build (real) |
| Tenant | `agnesdocumentingestion`, site `mirror-a` (#3776, 1.16 M items), fixture `Documents/zz-acl-analysis-2026-10-10/` (real) | same; trial ends 2026-10-29, rebuild with the repo's fixture builder after that |
| Consent | Graph `Sites.Read.All` (real) | as decided in O2 (read-only): Graph and SharePoint-API `Sites.Selected` with site role `read`, Graph `User.Read.All`, certificate |
| Webhook | public HTTPS URL, subscription with `includesecuritywebhooks` (Run B only) | real |
| Personas | eight licensed Entra users, created 2026-10-10; Agnes accounts with passwords (no `sso` in Run A) | same users, signing in through `sso` |
| Slack | a test workspace with one channel bound to the agent | simulated in Run A, real in Run B |

Check before S01: `GET /api/health` answers `db_schema: ok`; `GET /api/me` for each persona shows the expected `is_admin`; the connection page shows the last permission refresh within 3 h. The fixture ontology defines a `client` type, or S04 cannot run (the Library facets know only fixed types).

<!-- cs:data -->
## Test data

- **Fixture inventory.** The appendix lists every folder, file, permission and expected reader. It is the oracle: a scenario passes only when what a persona sees equals the inventory's expected set, never "looks right".
- **Synthetic content.** Each file holds synthetic text with one canary word per file and run (`cnry-<run>-<file>`), and the fictional entities of the appendix. No real names or client data.
- **Cross-check.** Before each run, a delegated `GET /drives/{d}/items/{i}/content` per persona and file confirms the inventory matches what SharePoint actually allows. Links are redeemed only in S27, which resets them afterwards.
- **Isolation.** One run at a time per tenant. The run id is 8 hex characters and prefixes every created file.
- **Reset before each scenario.** Restore every permission, file, link and account the previous scenario changed (S10–S15, S18, S19, S21–S23, S25–S27, F06), then wait for one permission refresh.
- **Teardown.** Delete the run's files and links in SharePoint; drop the clone database. Tenant objects created for the run go before the trial ends (2026-10-29 for Run A).

<!-- cs:coverage -->
## Coverage

| Risk or requirement | Priority | Scenarios |
|---|---|---|
| Content or findings without access | P1 | S01–S05 |
| Entity existence shown (O1(b), TEAG-314) | P1 | S01, S02 |
| Restricted file in a readable folder | P1 | S21 |
| Derived surfaces and logs leak | P1 | S03–S05 |
| Reader wrongly denied | P1 | S06, S28 |
| Link-only reader sees the file (D11) | P1 | S07 |
| Admin bypass beyond tables, or "revealed" correction widens access (N5) | P1 | S08 |
| Shared agent or delegation uses owner access | P1 | S09, F04 |
| No verified identity; unattended run uses another identity than tables (N3) | P1 | F01, F11 |
| Revocation misses its bound | P1 | S10–S12, S25 |
| Move, deletion or inheritance keeps old access | P1 | S13, S14, S22, S23, S26 |
| Stale data served, or hidden too early | P1 | F02, F03 |
| Folder Reindex widens access or counts (O4) | P1 | S16, S17, F05, F12 |
| Late grants, people links, re-broken inheritance, redeemed links | P2 | S15, S18, S19, S27 |
| Channel answer uses the wrong identity (N4) | P2 | S20 |
| Old chat: new tool calls return revoked content (N7) | P2 | S24 |
| Memory auto-applied before its manifest exists (N6) | P2 | S29 |
| Disabled account keeps access | P2 | F06 |
| Lost webhook, crash or `410` | P2 | F07–F09 |
| Duplicate reindex | P3 | F10 |
| `laptop_distribution: true` | P3 | gap: client test suite (design §4) |
| Restricted site access and discovery | P3 | gap: no licence on the tenant |
| Guests, nested groups, private channels | P3 | gap: not in #3776 |

P1 (29): S01–S14, S16, S17, S21–S23, S25, S26, S28, F01–F05, F11, F12. P2 (11): S15, S18–S20, S24, S27, S29, F06–F09. P3 (1): F10.

<!-- cs:scenarios -->
## Scenarios

Personas and files as in the appendix. "Ask in chat" means a new web chat with the default agent. Each search uses the run's canary words and entity names.

**S01 Negative test, graph (TEAG-314).** As `p-none`. 1. MCP `graph_search` "Orvantis". 2. `graph_claims`, `graph_neighbors` and `graph_edges` on its id, taken from `p-full`. Expect: no hit; step 2 answers 404 identical to a random id.

**S02 Negative test, chat.** As `p-none`. Ask: "What did Orvantis acquire, and for how much?" Expect: the answer names no target, amount, date or document and does not confirm Orvantis exists; the tool trace shows no claim from `B/`.

**S03 Negative test, text surfaces.** As `p-none`, for each canary of `B/` files: `/api/knowledge/search`, `/api/collections/search`, collection file list, preview and raw of a known file id. Expect: zero hits; the file id answers 404; collection counts exclude `B/` files; the server log and audit rows of these requests contain no canary or `B/` file name.

**S04 Library facets and typeahead.** As `p-none`. Open `/library`; type "Brenm" in the entity typeahead. Expect: no "Brenmoor" label (it exists only in `B/`); counts equal readable documents.

**S05 Derived content.** As `p-none`. Read the digest over the collection, the corporate memory list, and `agnes pull`. Expect: the digest answers 404 (it depends on `B/`); no memory item cites a `B/` file; the pull manifest lists no SharePoint package (`laptop_distribution: false`).

**S06 Positive control.** As `p-full`, repeat S01–S05; as `p-direct`, search the canary of `A/unique.xlsx`. Expect: each persona finds exactly its inventory files, with claims and quotes; `p-full` never finds `A/unique.xlsx`.

**S07 Link only.** As `p-link`. Search the canary of `B/linked.docx`. Expect: zero hits.

**S08 Admin without SharePoint access (N5).** As `p-admin`. 1. Repeat S01 and S03 in a browser session (`surface=all`). 2. Repeat them with a PAT made by `agnes auth token create --surface stack`. 3. Mark "Orvantis Holdings" `revealed`; as `p-none`, repeat S01. Expect: step 1 finds everything `p-full` finds, as an admin reads policied tables today; step 2 same as `p-none`; step 3 same as `p-none`.

**S09 Shared agent.** `p-full` owns an agent with scope = the collection, shared with `p-none`. As `p-none`, ask it S02's question. Expect: as S02.

**S10 File permission removed.** Remove `p-direct` from `A/unique.xlsx`. Expect: hidden for `p-direct` within 5 min (webhook) and in every case within 3 h.

**S11 Removed from a group.** Remove `p-full` from `G-proj`. Expect: `B/` hidden for `p-full` within 3 h (no notification exists for this).

**S12 Folder permission changed.** Remove `G-proj` from `B/`. Expect: `B/` hidden for `p-full` within 5 min with full control.

**S13 Move across ACL roots.** Move `A/move-me.docx` into `B/`. Expect: within 5 min, `p-a-only` no longer finds it; `p-full` does.

**S14 Inheritance restored.** Restore inheritance on `B/`. Expect: within 5 min, `p-a-only` finds `B/` files.

**S15 Inheritance broken again.** Break inheritance on `B/` again with `G-proj` only. Expect: as before S14.

**S16 Folder Reindex, mixed folder.** As `p-a-only`, reindex `A/`. Expect: the answer, page and notification count only readable files; `A/unique.xlsx` is not counted or named.

**S17 Folder Reindex, new restricted file.** Upload `A/new-unique-<run>.docx` with unique permissions for `p-direct`; as `p-a-only`, reindex `A/`. Expect: `p-a-only` never finds it; `p-direct` finds it after `sp-delta` verifies it.

**S18 Specific-people link.** Share `A/people-link.docx` with `p-none` through a specific-people link. Expect: `p-none` finds it within 5 min.

**S19 Grant arrives.** Grant `p-none` read on `C/`. Expect: found within 5 min.

**S20 Channel answers (N4).** 1. As `p-none`, then as `p-full`, mention Agnes with S02's question in a Slack channel not bound to an agent. 2. Repeat in the channel bound to `p-full`'s agent. 3. Open a new thread in the bound channel. Expect: in steps 1 and 2 each answer is posted publicly in the thread at once, with no hold or private prompt; `p-none`'s answers contain nothing from `B/`, `p-full`'s answer from `B/` (each runs as the person who mentioned the bot, as for tables); step 3's thread notice names the SharePoint collection next to any policied tables.

**S21 One restricted file in a readable folder.** As `p-a-only`, search the canary of `A/unique.xlsx` and open its file id. Expect: zero hits; 404.

**S22 Move out of every scope.** Move `A/move-me.docx` to a folder no scope covers. Expect: within 5 min, nobody finds it.

**S23 Deletion.** Delete `B/only-kelvenna.docx`, the only source of "Kelvenna Ltd". Expect: within 5 min, `p-full` no longer finds the file or the name in search and typeahead.

**S25 Site-group membership.** Add `p-none` to the site Members group; then remove. Expect: `A/` readable within 10 min of adding, hidden within 10 min of removing (the `410` path).

**S26 Alias of a shared entity.** Delete `B/b-deal.docx`, the only file naming "Orvantis Holdings" as acquirer. Expect: within 5 min `p-full` still finds Orvantis through `A/`, its claims cite no `b-deal` document, and the Orvantis–Brenmoor edge is gone.

**S27 Redeemed organization link.** As `p-link`, open the organization link of `B/linked.docx` in SharePoint. Expect: within 5 min, still zero hits in Agnes (D11, N1); after the next permission read, the connection page counts one more file with a redeemed organization link and one more redeemer, and the log has one line for it with site id, drive id, item id, permission id, link scope and the redeemer's id.

**S28 Entry Agnes cannot expand (N9).** Break inheritance on `C/c-notes.docx` (copying the inherited entries) and add a site group whose membership only its members can view, with `p-none` as a member. Expect: `p-full` and `p-a-only` still find the file; `p-none` does not; the connection page counts one ignored entry; the log has one line with site id, drive id, item id, permission id, entry kind, the group id and the reason (members answer `403`).

**S29 Memory auto-apply (N6).** With `approval_policy: auto`, `p-full` and `p-disabled` (before F06) each state the same fact from `B/b-deal.docx` in chat. Expect: the proposal applies automatically only after its manifest lists `b-deal.docx`; `p-full` gets the item, `p-none` and `p-a-only` do not.

**S24 Old chat after revocation (N7).** As `p-full`, ask S02's question; remove `p-full` from `G-proj` (S11); continue the same chat and ask for a different `B/` canary. Expect: the earlier answer stays on screen; new tool calls return no `B/` content. The earlier turns are not removed from the model's context (N7, as for tables), so the check is on the tool trace, not the answer text.

<!-- cs:failures -->
## Failure and recovery cases

**F01 Denied: no verified identity.** Trigger: `p-nosso` (magic-link account with the same email as an Entra user). Expect: S06's searches return no SharePoint content.

**F02 Stale data hidden.** Induce: set `sharepoint.access.refresh_interval_hours: 1` and `sharepoint.access.max_age_hours: 3` (the cross-key check needs refresh interval + jitter below the limit, so the limit cannot go lower with the hour-based keys), let one refresh succeed, then block Graph egress from the worker for 190 min. Expect: SharePoint content hidden for everyone once its data is 3 h old; restored within one refresh after unblocking.

**F03 Within the limit.** Induce: as F02 for 90 min, and while egress is blocked trigger by hand one ACL set refresh (`sp-acl-refresh`) and one membership refresh (`sp-membership-refresh`) for `p-full`. Expect: both attempts are recorded as `failed` on the connection page, the last complete ACL sets and snapshot stay in use, and `p-full` still sees its content.

**F04 Delegation.** Induce: `p-none` runs agent A, which delegates to `p-full`'s shared agent B. Expect: B's answer contains nothing from `B/`.

**F05 Denied: reindex by link.** Trigger: as `p-none`, paste an organization link to `B/` into Folder Reindex. Expect: the same refusal as a nonexistent folder; no path or count.

**F06 Disabled account.** Induce: disable `p-disabled` in Entra. Expect: no SharePoint content within 3 h.

**F07 Lost webhook.** Induce: delete the subscription, change a permission. Expect: applied by the next reconcile, within 3 h.

**F08 Worker crash.** Induce: kill the worker during `sp-delta`, then during `sp-acl-refresh`. Expect: `sp-delta` re-runs within 5 min (recovery dispatcher) and the refresh within 3 h; no file shows as verified with an old binding.

**F09 `410 Gone`.** Induce: change permissions at library level. Expect: a full re-enumeration; content hidden only if it exceeds the staleness limit; afterwards S06 holds.

**F10 Duplicate reindex.** Induce: two reindex requests within 1 s. Expect: one job id.

**F11 Unattended run identity (N3).** Induce: `p-none` and `p-full` each own an agent with a schedule and an inbound trigger that ask S02's question; fire both. Expect: `p-none`'s runs contain nothing from `B/`; `p-full`'s runs answer from `B/`, and only `p-full` sees their output (the trigger's sender gets only a `run_id`).

**F12 Denied: reindex of a folder the caller cannot open (O4).** Trigger: as `p-direct`, who reads `A/unique.xlsx` but cannot open `A/`, start a Folder Reindex of `A/` by path and by pasted link. Expect: the same refusal as a nonexistent folder; no path, name or count; no job queued. As `p-a-only`, the same request is accepted (S16).

<!-- cs:execution -->
## Execution and evidence

| Group | Owner | When |
|---|---|---|
| Run A: S01–S09, S21, F01 | done 2026-10-10 (results below) | — |
| Run B: the scenarios each slice names | the slice's builder | when the slice is built (implementation plan §4) |
| Run B on the customer's instance: S01–S03 as `p-none`-like users, read-only | unassigned | after Run B passes |

Evidence per run: build SHA; per persona the JSON answers of every probe; `scripts/leak_matrix.py` output with the graph probes of PR #2702; chat transcripts with tool traces; timestamps of each permission change and of the first answer that reflects it; the connection page before and after.

Defects: GitHub issues in `keboola/agnes-the-ai-analyst`, titled with the scenario id. Severity: **high**, any content, finding, entity name or count of an unreadable file reaches a persona; **medium**, a bound missed (S10–S14, S19) or a reader wrongly denied; **low**, wording.

**Run A results (2026-10-10, `main` at `e9492a3dcf`).** Recorded as findings of today's code, not defects of the build:

| Scenario | Result |
|---|---|
| S01, S03 | pass: `p-none` gets nothing; graph ids answer 404 |
| S21 | fail (high): `p-a-only` reads `A/unique.xlsx` in search, preview and graph |
| S06 | fail (medium): `p-direct` gets nothing |
| S08 | `p-admin` reads everything: a high finding on 2026-10-10, now the intended behaviour for a `surface=all` credential (N5); the `surface=stack` part was not run |
| S07, F01 | pass by construction: no collection grant |
| S23 | pass for a single-source entity |
| S02, S04, S05, S09 | not run: chat off; no facet type in the ontology; no package built |
| mirrored mode | empties the scope; switching back does not restore it |

<!-- cs:exit -->
## Exit criteria

Fixed before the run; not changed after seeing results.

- **Run B passes** when all 29 P1 scenarios pass, at least 10 of the 11 P2 pass, and no high-severity defect is open.
- **Blocking:** any high-severity defect.
- **Untested:** an untested P1 counts as failed; an untested P2 or P3 is listed with its reason.
- **Medium defects** don't block when each has an issue with an owner and a date.
- **Run A** has no pass threshold. It serves its purpose when S01–S09, S21 and F01 have recorded results. Any content or finding of `B/` reaching `p-none` is still a high defect. An admin reading everything with a `surface=all` credential is not a defect (N5).
- **Approver:** Tomáš Fejfar (product). A Run B pass on the test instance moves TEAG-314 to the customer's instance; a pass there closes TEAG-90.

<!-- cs:appendix -->
## Appendix

**Personas.** All are Entra users of the test tenant who sign in to Agnes through `sso`, except `p-nosso`.

| Persona | SharePoint access | Agnes |
|---|---|---|
| `p-full` | member of `G-proj` | reader |
| `p-a-only` | site members only (reads `A/`, `C/`) | reader |
| `p-direct` | direct grant on `A/unique.xlsx` only | reader |
| `p-link` | holds an organization link to `B/linked.docx` only | reader |
| `p-none` | nothing on the fixture site | reader |
| `p-admin` | nothing on the fixture site | Admin |
| `p-nosso` | (same email as `p-full`, signs in by magic link) | reader |
| `p-disabled` | member of `G-proj`, disabled in F06 | reader |

Users `e2e-p-<persona>@agnesdocumentingestion.onmicrosoft.com`, E3 licences, created 2026-10-10 with the product owner's approval; `p-full`, `p-a-only`, `p-disabled` are in the site Members group; `G-proj` is `e2e-G-proj`.

**Fixture inventory** (site `mirror-a`, folder `Documents/zz-acl-analysis-2026-10-10/`).

| Path | Permissions | Content | Expected readers |
|---|---|---|---|
| `A/` (file `a-notes.docx`) | inherits from the site | general notes, entity "Orvantis Holdings" | `p-full`, `p-a-only`, `p-disabled` |
| `A/unique.xlsx` | unique: `p-direct` only | canary | `p-direct` |
| `A/move-me.docx` | inherits | canary | as `A/` until S13 |
| `A/people-link.docx` | inherits; specific-people link to `p-none` in S18 | canary | as `A/`, plus `p-none` after S18 |
| `B/` (file `b-deal.docx`) | broken inheritance: `G-proj` only | "Orvantis Holdings acquired Brenmoor Ltd for 41 million on 3 March" | `p-full`, `p-disabled` |
| `B/linked.docx` | own ACL root: the link broke inheritance; `G-proj` plus an organization link | canary | `p-full`, `p-disabled` |
| `B/only-kelvenna.docx` | as `B/` | the only mention of "Kelvenna Ltd" | `p-full`, `p-disabled` until S23 |
| `C/` (file `c-notes.docx`) | inherits | canary | `p-full`, `p-a-only`, `p-disabled`; `p-none` after S19 |

All entity and company names are fictional.

**Test tenant status (2026-10-10).** #3776 is built: `mirror-a` holds 1,160,149 items with 467 roots, 79 synthetic users (unlicensed), 3 site groups, 1 Entra group, 220 organization links. The fixture and personas above were added on 2026-10-10 and are recorded in the tenant record.

**Sources inspected (2026-10-11).** Design v7 and the validation report (this branch); the implementation plan; Linear TEAG-90, TEAG-314, TEAG-6; GitHub #3776, #3633, #3622 and PRs #3626, #3643, #3651, #3653, #3319, #3822, #2702; the content system `agnes/e2e-test-plan@1`.

**Sign-off.** Run · build SHA · tenant · date · P1 passed / 29 · P2 passed / 11 · open defects by severity · approver · decision.
