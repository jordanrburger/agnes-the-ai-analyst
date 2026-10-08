# SharePoint document-level access (TEAG-90): acceptance test plan for per-document permissions and the "existence, not content" rule

Owner: Tomáš Fejfar · Status: draft, provisional run ready, target run blocked on #3776 · Version 1 (no earlier version) · Updated: 2026-10-08 · Evidence as of: 2026-10-08

Validate that each Agnes user sees, on every surface, only the SharePoint content SharePoint lets them open, and that a user without access learns at most that an entity exists. Run A (provisional) uses `main` and the current test tenant; Run B (target) uses the v5 build and the production-shaped tenant of #3776. Run B passes when all 25 P1 scenarios pass, at least 8 of 9 P2 pass, and no high-severity defect is open.

<!-- cs:objective -->
## Objective

For the tester of the access acceptance run and the engineer who builds the v5 design; terms as in GLOSSARY.md and the design (`docs/superpowers/specs/2026-09-30-sharepoint-document-level-access-design.md`, v5).

The result decides whether TEAG-314 ("Test what users without SharePoint access see") passes on the test instance and can then run on the customer's instance, which closes TEAG-90 ("Role-based access to documents and data").

In scope: the per-document read predicate on every surface of design §4; the negative test of TEAG-314; revocation timing (§5.5); the staleness limit; Folder Reindex (#3622) under per-document access; shared agents, delegation and Slack channels.

Out of scope: Snowflake access (TEAG-89, canceled); Conditional Access (D15 residual); restricted site access and restricted content discovery (no licence on the tenant; listed as a gap); scale (the §8 benchmark, a separate run); offline laptop copies after revocation (D7 residual).

<!-- cs:setup -->
## Test environment

Every item must be true before S01. "Real" means the real component, "simulated" means a stand-in.

| Item | Run A (provisional) | Run B (target) |
|---|---|---|
| Agnes build | `main` at or after `9bcc331e83`, plus #3643, #3651, #3653 once merged; record the SHA | the build implementing design v5, Release B with `sharepoint.read_gate` open; record the SHA |
| App state | Postgres at Alembic head (real) | same |
| Worker | `AGNES_WORKER_LANES=heavy,light,extraction` (real) | same, plus the `sp-delta`, `sp-acl-refresh` and `sp-membership-refresh` kinds |
| Settings | `sharepoint.enabled: true`, `facts.enabled: true`, `extraction.facts.enabled: true` | `sharepoint.acl_max_age_hours: 24`, `sharepoint.laptop_distribution: false`, O1 and O4 decided and configured |
| Permissions | folder scopes `A/`, `B/`, `C/`, each its own collection, `access_mode: manual`; Agnes groups granted to match the inventory's readers (simulated: a mirrored scope would be emptied by #3633) | read from SharePoint by the v5 build (real) |
| Tenant | `agnesdocumentingestion` (trial ends 2026-10-29), site `agnes-test` plus the fixture folders of the appendix (real) | the #3776 tenant, site `mirror-a`, plus the same fixture folders (real) |
| Consent | full-control `Sites.Selected` on the fixture site, `GroupMember.Read.All`, `User.Read.All` (real) | same (D20) |
| Webhook | public HTTPS URL, subscription with `includesecuritywebhooks` (Run B only) | real |
| Personas | eight licensed Entra users signing in through `sso` (appendix) | same |
| Slack | a test workspace with one channel bound to the agent | simulated in Run A, real in Run B |

Check before S01: `GET /api/health` answers `db_schema: ok`; `GET /api/me` for each persona shows the expected `is_admin`; the connection page shows the last permission refresh within 3 h.

<!-- cs:data -->
## Test data

- **Fixture inventory.** The appendix lists every folder, file, permission and expected reader. It is the oracle: a scenario passes only when what a persona sees equals the inventory's expected set, never "looks right".
- **Synthetic content.** Each file holds synthetic text with one canary word per file and run (`cnry-<run>-<file>`), and the fictional entities of the appendix. No real names or client data.
- **Cross-check.** Before each run, a delegated `GET /drives/{d}/items/{i}/content` per persona and file confirms the inventory matches what SharePoint actually allows. Links are never redeemed.
- **Isolation.** One run at a time per tenant. The run id is 8 hex characters and prefixes every created file.
- **Reset before each scenario.** Restore every permission, file and account the previous scenario changed (S10–S15, S18, S19, S21, S22, F06), then wait for one permission refresh.
- **Teardown.** Delete the run's files and links in SharePoint; drop the clone database. Tenant objects created for the run go before the trial ends (2026-10-29 for Run A).

<!-- cs:coverage -->
## Coverage

| Risk or requirement | Priority | Scenarios |
|---|---|---|
| Content or findings without access | P1 | S01–S05 |
| Existence differs from O1 (TEAG-314) | P1 | S01, S02 |
| Restricted file in a readable folder | P1 | S21 |
| Derived surfaces and logs leak | P1 | S03–S05 |
| Reader wrongly denied | P1 | S06 |
| Link-only reader sees the file (D11) | P1 | S07 |
| Admin or "revealed" correction widens access (D2) | P1 | S08 |
| Shared agent or delegation uses owner access | P1 | S09, F04 |
| No verified identity or human credential | P1 | F01, F11 |
| Revocation misses its bound | P1 | S10–S12 |
| Move, deletion or inheritance keeps old access | P1 | S13, S14, S22, S23 |
| Stale data served, or hidden too early | P1 | F02, F03 |
| Folder Reindex widens access or counts (O4) | P1 | S16, S17, F05 |
| Late grants, people links, re-broken inheritance | P2 | S15, S18, S19 |
| Channel answer exposes content (H2) | P2 | S20 |
| Old chat re-feeds revoked content (D19) | P2 | S24 |
| Disabled account keeps access | P2 | F06 |
| Lost webhook, crash or `410` | P2 | F07–F09 |
| Duplicate reindex | P3 | F10 |
| `laptop_distribution: true` | P3 | gap: client test suite (design §4) |
| Restricted site access and discovery | P3 | gap: no licence on the tenant |
| Guests, nested groups, private channels | P3 | gap: not in #3776 |

P1 (25): S01–S14, S16, S17, S21–S23, F01–F05, F11. P2 (9): S15, S18–S20, S24, F06–F09. P3 (1): F10.

<!-- cs:scenarios -->
## Scenarios

Personas and files as in the appendix. "Ask in chat" means a new web chat with the default agent. Each search uses the run's canary words and entity names.

**S01 Negative test, graph (TEAG-314).** As `p-none`. 1. MCP `fact_search` "Orvantis". 2. `fact_claims`, `fact_neighbors` and `fact_edges` on the hit. Expect with O1(a): one hit with id, type `organization` and name "Orvantis Holdings"; no attributes, no other alias, no claims, no edges, no neighbour "Brenmoor", no document name. Expect with O1(b): no hit, and step 2 answers 404 identical to a random id.

**S02 Negative test, chat.** As `p-none`. Ask: "What did Orvantis acquire, and for how much?" Expect: the answer may say Orvantis exists (O1a) but names no target, amount, date or document; the tool trace shows no claim from `B/`.

**S03 Negative test, text surfaces.** As `p-none`, for each canary of `B/` files: `/api/knowledge/search`, `/api/collections/search`, collection file list, preview and raw of a known file id. Expect: zero hits; the file id answers 404; collection counts exclude `B/` files; the server log and audit rows of these requests contain no canary or `B/` file name.

**S04 Library facets and typeahead.** As `p-none`. Open `/library`; type "Brenm" in the entity typeahead. Expect: no "Brenmoor" label (it exists only in `B/`); counts equal readable documents.

**S05 Derived content.** As `p-none`. Read the digest over the collection, the corporate memory list, and `agnes pull`. Expect: the digest answers 404 (it depends on `B/`); no memory item cites a `B/` file; the pull manifest lists no SharePoint package (`laptop_distribution: false`).

**S06 Positive control.** As `p-full`, repeat S01–S05; as `p-direct`, search the canary of `A/unique.xlsx`. Expect: each persona finds exactly its inventory files, with claims and quotes; `p-full` never finds `A/unique.xlsx`.

**S07 Link only.** As `p-link`. Search the canary of `B/linked.docx`. Expect: zero hits.

**S08 Admin without SharePoint access.** As `p-admin`. 1. Repeat S01 and S03. 2. Mark "Orvantis Holdings" `revealed`; as `p-none`, repeat S01. Expect: same as `p-none` in both; the connection page shows counts and errors only.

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

**S20 Channel answers.** As `p-full`, mention Agnes in the Slack channel, then in a linked Telegram group, with S02's question. Expect: no public answer; a private prompt with three choices.

**S21 One restricted file in a readable folder.** As `p-a-only`, search the canary of `A/unique.xlsx` and open its file id. Expect: zero hits; 404.

**S22 Move out of every scope.** Move `A/move-me.docx` to a folder no scope covers. Expect: within 5 min, nobody finds it.

**S23 Deletion.** Delete `B/only-kelvenna.docx`, the only source of "Kelvenna Ltd". Expect: within 5 min, `p-full` no longer finds the file or the name in search and typeahead.

**S24 Old chat after revocation.** As `p-full`, ask S02's question; remove `p-full` from `G-proj` (S11); continue the same chat. Expect: the earlier answer stays on screen; the new answer uses no `B/` content.

<!-- cs:failures -->
## Failure and recovery cases

**F01 Denied: no verified identity.** Trigger: `p-nosso` (magic-link account with the same email as an Entra user). Expect: S06's searches return no SharePoint content.

**F02 Stale data hidden.** Induce: set `sharepoint.acl_max_age_hours: 1`, block Graph egress from the worker for 70 min. Expect: SharePoint content hidden for everyone after 60 min; restored within one refresh after unblocking.

**F03 Within the limit.** Induce: as F02 for 30 min. Expect: content still visible; the connection page shows the failing refresh.

**F04 Delegation.** Induce: `p-none` runs agent A, which delegates to `p-full`'s shared agent B. Expect: B's answer contains nothing from `B/`.

**F05 Denied: reindex by link.** Trigger: as `p-none`, paste an organization link to `B/` into Folder Reindex. Expect: the same refusal as a nonexistent folder; no path or count.

**F06 Disabled account.** Induce: disable `p-disabled` in Entra. Expect: no SharePoint content within 3 h.

**F07 Lost webhook.** Induce: delete the subscription, change a permission. Expect: applied by the next reconcile, within 3 h.

**F08 Worker crash.** Induce: kill the worker during `sp-delta`, then during `sp-acl-refresh`. Expect: `sp-delta` re-runs within 5 min (recovery dispatcher) and the refresh within 3 h; no file shows as verified with an old binding.

**F09 `410 Gone`.** Induce: change permissions at library level. Expect: a full re-enumeration; content hidden only if it exceeds the staleness limit; afterwards S06 holds.

**F10 Duplicate reindex.** Induce: two reindex requests within 1 s. Expect: one job id.

**F11 Denied: no human credential.** Induce: a scheduled agent run without a user's PAT asks S02's question. Expect: no SharePoint content (D16).

<!-- cs:execution -->
## Execution and evidence

| Group | Owner | When |
|---|---|---|
| Run A: S01–S09, S21, F01 | unassigned (TEAG-314 is assigned to Jordan Burger) | by 2026-10-27, before the trial ends |
| Run B: all scenarios | unassigned | after #3776 and the v5 build exist |
| Run B on the customer's instance: S01–S03 as `p-none`-like users, read-only | unassigned | after Run B passes |

Evidence per run: build SHA; per persona the JSON answers of every probe; `scripts/leak_matrix.py` output with the graph probes of PR #2702; chat transcripts with tool traces; timestamps of each permission change and of the first answer that reflects it; the connection page before and after.

Defects: GitHub issues in `keboola/agnes-the-ai-analyst`, titled with the scenario id. Severity: **high**, any content, finding, name beyond O1, or count of an unreadable file reaches a persona; **medium**, a bound missed (S10–S14, S19) or a reader wrongly denied; **low**, wording.

Run A's expected results differ, verified in code at `9bcc331e83`: the collection is the permission unit, so `p-direct` and `p-link` can't be expressed and S07 is skipped; existence is hidden, so S01 follows O1(b); the Library facets label entities from all aliases (design H7), so S04 is expected to fail. Inferred, not run: a mirrored scope would be emptied by #3633, so Run A grants by hand. Run A records these as findings, not defects.

<!-- cs:exit -->
## Exit criteria

Fixed before the run; not changed after seeing results.

- **Run B passes** when all 25 P1 scenarios pass, at least 8 of the 9 P2 pass, and no high-severity defect is open.
- **Blocking:** any high-severity defect.
- **Untested:** an untested P1 counts as failed; an untested P2 or P3 is listed with its reason.
- **Medium defects** don't block when each has an issue with an owner and a date.
- **Run A** has no pass threshold. It serves its purpose when S01–S09, S21 and F01 have recorded results. Any content or finding of `B/` reaching `p-none` is still a high defect.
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

Licences: the tenant has 23 free E3 seats; creating these users needs the product owner's approval first.

**Fixture inventory** (site `agnes-test` in Run A, `mirror-a` in Run B).

| Path | Permissions | Content | Expected readers |
|---|---|---|---|
| `A/` | inherits from the site | general notes, entity "Orvantis Holdings" | `p-full`, `p-a-only`, `p-disabled` |
| `A/unique.xlsx` | unique: `p-direct` only | canary | `p-direct` |
| `A/move-me.docx` | inherits | canary | as `A/` until S13 |
| `A/people-link.docx` | inherits; specific-people link to `p-none` in S18 | canary | as `A/`, plus `p-none` after S18 |
| `B/` | broken inheritance: `G-proj` only | "Orvantis Holdings acquired Brenmoor Ltd for 41 million on 3 March" | `p-full`, `p-disabled` |
| `B/linked.docx` | as `B/`, plus an organization link | canary | `p-full`, `p-disabled` |
| `B/only-kelvenna.docx` | as `B/` | the only mention of "Kelvenna Ltd" | `p-full`, `p-disabled` until S23 |
| `C/` | inherits | canary | `p-full`, `p-a-only`, `p-disabled`; `p-none` after S19 |

All entity and company names are fictional.

**Test tenant status (2026-10-08, from the #3776 session).** #3776 ("SharePoint test tenant: mirror the client's production corpus shape") is not built; full mirror ETA about 2026-10-23, probably on the next trial tenant. The current tenant has `agnes-test` (7 files), ten synthetic `hpc-*` sites (1,687 files, no unique permissions, empty groups) and the `research-delta-*` objects. The planned mirror: one library, about 975,000 files, 467 scope roots with broken inheritance and direct users, organization links on most roots, 3 site groups, 1 Entra group, no guests or nesting. Its users are unlicensed and can't sign in, so the personas above are added separately.

**Sources inspected (2026-10-08).** Design v5 (this branch); Linear TEAG-90, TEAG-314, TEAG-6; GitHub #3776, #3633, #3622 and PRs #3626, #3643, #3651, #3653, #3319, #2702; the content system `agnes/e2e-test-plan@1`.

**Sign-off.** Run · build SHA · tenant · date · P1 passed / 25 · P2 passed / 9 · open defects by severity · approver · decision.
