# 03 — Which surfaces read or re-serve source data, and which derived artifacts carry it?

Type: research
Status: resolved
Blocked by: —

## Question

Every read surface (REST, MCP, CLI, chat sandbox, data apps, artifacts, search) and every artifact derived from source content (parquet, snapshots, chunks, embeddings, facts, digests, memory, session analysis), with the check each uses today.

## Answer

**Read surfaces and the check each uses today** (per-surface, no shared decision point):

| Surface | Check |
|---|---|
| REST `/api/query` | `can_access_table` + `rewrite_sql` (policy) |
| v2 scan / sample / schema, catalog | table check + `policied_relation` |
| manifest / `agnes pull` | table check + policy fingerprint (`app/api/sync.py:2452`) |
| snapshots | fingerprint staleness |
| MCP per-table tools | table check + policy |
| MCP passthrough | upstream per-user credential |
| chat sandbox | session JWT → the REST checks above |
| data apps | owner or viewer identity (owner ∩ viewer) |
| artifacts live data | `shared` = service user, `viewer` = reader |
| collection search | collection grant + audience tier |
| knowledge search (REST + MCP) | collection + table checks, **no audience tier** |
| citations / attachments | table check |
| knowledge digests | separate `KNOWLEDGE_DIGEST` grant |

**Derived artifacts:** materialized parquet, snapshots, `knowledge.duckdb` chunk artifacts, embeddings, claims/facts (inherit `corpus_id` → collection-scoped), knowledge digests (LLM summaries over several collections), corporate memory (pooled `CLAUDE.local.md`), agent memory, session facets/topics, chat transcripts.

**Already escaping the source ACL (fix candidates independent of this effort):**
1. Knowledge digests are gated by their own grant with no check the reader reaches the source collections (`app/api/knowledge_digests.py:17-19`, `app/api/knowledge_search.py:511-529`).
2. Unified search and knowledge distribution filter by collection only, not audience tier (`docs/unstructured-data-permissions.md:465-466`, `app/api/sync.py:2666-2681`).
3. `accessible_collection_ids` unions in collections the caller *created* (`app/auth/access.py:900-932`), so the creator of a mirrored collection keeps reach regardless of the SharePoint ACL.
4. Corporate memory carries no source ACL (`services/corporate_memory/collector.py`).
5. Not verified: provenance on agent memory, memory domains, session analysis, `shared` artifacts, chat transcripts.
