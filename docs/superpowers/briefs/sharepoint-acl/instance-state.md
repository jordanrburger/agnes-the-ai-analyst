# SharePoint → knowledge graph → ACL: current state (2026-09-25)

Sources: code on this branch (= main @ e54cffb35), `docs/unstructured-data-permissions.md`,
`~/dev/keboola/agnes-infra-cuesta`, Slack (#tmp_cuesta_star, #out_keboola-cuesta-star, #team-agnes).
Items marked ✅ were re-checked by hand; the rest come from code-reading subagents with file:line cites.

## 1. Data flow, step by step

| # | Stage | Where | Tables | Gate (default) |
|---|---|---|---|---|
| 1 | Connection + app-only auth (cert/secret, client-credentials) | `connectors/sharepoint/settings.py:196`, `graph_client.py:251` | `source_connections` (config.scopes[] incl. `access_mode`, `drive_id`, `audience_classes`, `acl_zones`) | `sharepoint.enabled` (false) |
| 2 | Delta crawl (`corpus-extraction`, sharded above 5000 docs) | `crawler.py:7547 run_builtin_crawl`, `_crawl_drive :6197` | `sharepoint_connection_state` (kind `crawl*`), `sharepoint_crawl_items`, `extraction_runs` | triggered manually / `/extraction/run-due` schedule / Graph webhook |
| 3 | Download → markdown (markitdown, LibreOffice), optional OCR | `crawler.py:4803 _prepare_document`, `src/ingest/convert.py` | original bytes discarded, only markdown kept | `extraction.scan_ocr.enabled` (false) |
| 4 | Anonymization (fail-closed) | `crawler.py:4955`, `src/anonymization.py:1336` | — | per-scope `anonymize` |
| 5 | File + chunks (routed to deepest ACL zone collection, else scope collection) | `crawler.py:3339 _route_collection`, `app/api/collections.py:1345`, `src/ingest/runner.py:83` | `corpus_files`, `corpus_file_sources` (source_url never set), `corpus_chunks` (text/embedding/tsv) | — |
| 6 | Fact extraction (1 LLM call/doc, verbatim-quote check) | `facts_extraction.py:5935/5984`, ship via `app/api/facts.py:776 _facts_ingest_core` | `facts`, `fact_aliases`, `fact_alias_sources(corpus_id)`, `edges`, `claims(corpus_file_id, corpus_id, quote, audience=NULL)` | `extraction.facts.enabled` + `facts.enabled` (both false) |
| 7 | Consolidation: orphan sweep, duplicate *proposals* only (`merge_facts`/`split_fact` have no prod caller) | `facts_pg.py:5007/5199` | | |
| 8 | Retrieval: REST `/api/facts/*`, MCP `fact_*`, `collections_search`, `knowledge_search`, `agnes pull` (per-collection knowledge.duckdb) | `app/api/facts.py`, `app/api/mcp/foundation_tools.py:2157+`, `src/search/unified.py` | | |

Worked example — `Site/Docs/Contracts/Acme.docx`, delta item X:
`corpus_files(F, corpus_id=C)` + `corpus_file_sources(graph:X)` + N `corpus_chunks` →
extraction yields `facts(Fa organization:acme)` + `claims(Fa, F, C, "…Acme s.r.o.…", audience NULL)` →
user asks chat → `fact_search("acme")` → repo filters claims to `corpus_id ∈ accessible_collection_ids(user)` →
`fact_claims(Fa)` returns quote + doc name/path (no link).

## 2. Permission model (as coded)

- **The permission unit is the collection** (`file_corpora`), never the file. Chunks, claims and distributions inherit
  `corpus_id`. Facts/edges have no ACL of their own; visibility = derived from readable claims
  (`facts_pg.py:1877 _visibility_predicate` ✅ via `_readable_ids :499` → `app/auth/access.py::accessible_collection_ids`).
- `facts.visibility_mode = any_evidence` (default): an entity is visible if ANY claim is readable; attrs/claims are
  projected from readable claims only. → entity existence crosses collections by design.
- Who can read a collection: groups with a `resource_grants` row, its `created_by`, Admin. Grants are additive, no deny.
- **SharePoint mirroring** (`connectors/sharepoint/acl_sync.py`), per scope, `access_mode`:
  - `manual` (**default** ✅ `app/api/admin_sharepoint.py:289,413`): SharePoint ACLs NOT consulted. An
    `acl_snapshot:<scope>` row is still written but is informational only.
  - `mirrored`: every `acl_sync.interval_hours` (4) reads the **scope root's** `/permissions` + `transitiveMembers`
    (app-only), writes `entra:<oid>` / `sp-direct:<scope>` groups + collection grants; match to Agnes users **by email**.
    Daily subtree sweep: broken-inheritance folders → new "zone" collections; unique-permission **files are excluded**
    (not ingested / purged).
  - Honored: Entra/M365 groups, direct users, site groups ONLY if mapped in `config.acl_site_group_map` ✅.
    Not honored: sharing links (all kinds), guests, apps, unmapped site groups.
  - `acl_sync.guarantee_mode = must_not` (default): after `max_stale_hours` (72) without a successful run, mirrored
    grants are suspended (deleted) ✅ `acl_sync.py:1199`.
- **Audience classes** (two detail levels inside one collection): API-only, and the built-in extraction never tags
  claims ✅ `facts_extraction.py:3375`. Under `must_not`, untagged claims in a tiered collection are admin-only
  → turning tiers on today would hide the whole collection's graph from non-admins (inferred from `_audience_context`).

## 3. Cuesta — what is actually on

| Control | State | Evidence |
|---|---|---|
| Image | stable-2026.09.2570 (1.0.1), manual upgrades | `agnes-infra-cuesta/terraform/terraform.tfvars:84-85` |
| `sharepoint.enabled` | ON (env-forced by extraction worker) | tfvars:123 → module tpl renders `AGNES_SHAREPOINT_ENABLED=1` |
| facts/extraction flags | on in the `/data/state/instance.yaml` overlay (not in repo); graph exists | Slack Sep 4: 552k facts |
| Collection layout | 00_Customers = ONE collection, 282k files / 14.3M chunks | Slack Sep 4 |
| Grants | manual: Principals (all data), Everyone restricted; `cuesta-admin` group deleted Sep 3 | Slack Sep 3–4 |
| Scope `access_mode` | `manual` (default; "mirroring currently disabled" — Zdeněk Sep 4) | not verifiable from repo (DB) |
| Entra app | `Sites.Selected` **Read** per site; no FullControl, no application `GroupMember.Read.All` | Slack Aug 27, Aug 31; no sign consent was requested |
| Login | `sso` provider (Entra OIDC), not `microsoft`; no `MICROSOFT_*` env | tfvars; Slack Sep 24 |
| Version | ACL features all in 1.0.1 | CHANGELOG |

## 4. Why "just flip it on" won't meet Cuesta's requirement

1. **Consent missing**: mirroring needs full control on the sites (for `/permissions` + `hasUniqueRoleAssignments`) and
   application `GroupMember.Read.All`.
2. **Granularity mismatch**: Cuesta shares ad hoc at user level (Sep 16 call). Mirroring expresses only scope-root
   ACL + broken-inheritance folders as zones; every uniquely-permissioned *file* gets excluded from the corpus, i.e. the
   knowledge is dropped rather than restricted. With one 282k-file scope, the effect is unknown — measure first
   (`acl-snapshot`, subtree sweep dry numbers).
3. **Sharing links / site groups / Teams private channels** aren't honored unless site groups are mapped. Dylan said
   access comes from Entra groups + private-channel membership — private channel sites need checking.
4. The manual **Principals / Everyone grants are additive** and must be removed from mirrored collections, else they
   keep widening access.
5. **Identity by email**: every SharePoint user must have an Agnes account with the same email.
6. **Knowledge ≠ document** (Sep 17 decision: ontology/entity existence open to all, findings restricted). Code
   partially matches: `any_evidence` exposes entity existence, attrs/quotes are restricted. But
   `fact_alias_sources` isn't cleaned on claim delete/move (`facts_pg.py:1699`, `:1745`) → a name from a purged or
   moved doc can still show.

## 5. Gaps in the guarantee even when mirrored

- Revocation: 4 h at the root, ~1 day for a new unique-permission file/folder (served to the scope audience until the
  sweep), and worst case ~76 h before `must_not` suspends. No `deltashowsharingchanges` / `includesecuritywebhooks` ✅.
- `transitiveMembers` failure → keeps the old membership, marks `stale` not failed → suspension never fires ✅ `acl_sync.py:1055`.
- `microsoft_sync` memberships refresh only at sign-in.
- The scope collection's `created_by` = the confirming admin → that person keeps access permanently via the ownership rule.
- `knowledge_search` + `agnes pull` are not tier-aware (matters only once audience tiers are used).
- Admin `revealed` correction returns attrs across collections.
- Derived copies (chat transcripts, memory, digests, artifacts) are not governed by the source ACL.
- `sharepoint.enabled=false` freezes existing mirrored grants (no suspension).

## 6. Doc vs code disagreements

- `unstructured-data-permissions.md:256,266` "login sync and mirroring use separate group rows" → code unifies on
  `entra:<oid>` (`src/entra_identity.py:21`, `app/auth/microsoft_group_sync.py:232`).
- same doc `:334` "site groups never mirrored" → `acl_site_group_map` exists ✅.
- same doc §4 "claims are tagged at index time, re-index to retag" → the built-in pipeline never tags ✅.
- `acl_sync.py:61` "weekly" sweep + fallback 7 days vs switch default 1 day.
- `acl_sync.py:1041` "no scope carries drive_id" is stale; `ingest_gate.py:4-9` describes a removed env handoff.
- Docstrings still reference retired `extraction.enabled` (`services/scheduler/__main__.py:393,1235`, `app/worker/runtime.py`).

## 7. To verify on the Cuesta box

- `GET /api/admin/sharepoint/connections` → each scope's `access_mode`, `drive_id`, `audience_classes`;
  `config.acl_sync_last_run`, `acl_sync_last_success_at`, `acl_zones`, `acl_site_group_map`.
- `agnes admin sharepoint acl-snapshot <id>` → which principal types actually sit on 00_Customers.
- `/admin/server-config` → `facts.*`, `acl_sync.*`, `auth.*`.
- `/admin/access` → grants on the 00_Customers collection, and "Simulate a person".
- `scripts/leak_matrix.py` against personas.
