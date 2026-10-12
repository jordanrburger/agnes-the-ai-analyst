# Company knowledge

**In Agnes:** Memory, Collections

Agnes finds your company's documents, applies the rules your organization has written down, and remembers your own preferences, so nobody has to explain the same thing twice.

> **Status:** Available

**Requires:** each card carries its own badge. Document facts need Postgres app-state and an AI provider key; personal memory needs Postgres app-state and the web chat.

## Why it matters {#why}

Data tells you what happened; knowledge tells you how to read it: "partner revenue is booked a month late". That knowledge often sits in a few heads and in folders an AI assistant does not search. This page answers three questions:

- **Find documents.** Where is the contract, the policy, the project note, and what exactly does it say?
- **Apply company knowledge.** How does the agent learn the rules and caveats your organization has agreed on?
- **Remember my preferences.** How does the chat keep what you told it last time, and only what you approved?

**Scenario.** A finance analyst asks for last quarter's partner revenue. The agent already has the Finance rule "partner revenue lags by one month", shifts the period, says why, and quotes the contract clause from the "Partner agreements" collection.

## What you can do {#can-do}

### Find documents

**Search documents by meaning** · Available — A *collection* is a named set of documents in the Library, uploaded or brought in from a connected source. Search combines exact words with meaning, so "how do we book refunds" also finds a paragraph about credit notes.

**Ask one question across everything** · Available — One search covers documents, knowledge items, metric definitions, the glossary and the table catalog. The agent uses it when a question calls for it.

**See facts with the sentence they came from** · Admin turns on — Agnes can read documents and keep *claims*: statements about a client, person or engagement, each with its exact quote and date. A file's page shows them with a **Quote** on every row and flags when another document you can open says something different.

**Bring in SharePoint** · Admin turns on — An admin connects SharePoint sites or folders; they become collections that stay in sync. Per folder the admin decides whether names are pseudonymized and whether SharePoint's own permissions are mirrored. If you can read a collection, you can ask for one folder to be reindexed now, except in pseudonymized folders.

### Apply company knowledge

**Shared knowledge by topic** · Available — Short, reviewed knowledge items are grouped into *memory domains* such as Finance or Sales, on the **Memory** page. Items marked **Required** reach every agent that may use the domain. You vote items up (useful) or down (outdated) and can dismiss optional items from what your own agent receives.

**Decide whether your sessions may improve company knowledge** · Available — On **Memory mining** you opt in or out; you are out until you opt in. Only opted-in people are included when an admin starts a mining run, and anything proposed is checked for personal data, credited to you and reviewed before it goes live. Mining itself is early: today a run yields only a placeholder proposal (see [How it works](#how)).

### Remember my preferences

**The chat remembers what you approve** · Admin turns on — The chat can remember a standing preference ("answer in Czech", "amounts in thousands") or what you work on. Nothing is kept until you press **Save**. All your notes are on **What Agnes remembers** in your account menu, where you edit, remove or restore them. You can switch memory off for yourself, or start one conversation with **Chat without memory**.

**Each agent keeps its own notebook** · Available — An agent you build can keep notes between runs. You decide whether it may write them at all, only propose them, or write directly. See [Agents that work for you](p05-agents).

## How it looks {#looks}

```screenshot
path: /library/<collection-slug>/f/<file-id>
state: a document with the Knowledge graph section open, one row expanded to its Quote, one row marked as differing elsewhere
crop: the Knowledge graph section
caption: Every fact on a file's page carries the sentence it came from.
```

```screenshot
path: /library
state: the Library scrolled to the Files, Apps and Memory bands, with several memory domains marked "Agents can query this"
crop: list area only, without the rail
caption: In the Library, shared memory domains sit next to files and apps, and each row says whether your agents can query it.
```

```screenshot
path: /me/memories
state: one note in "Waiting for you", three "Active", one "Removed"; the "Remember things about me" setting visible
crop: full content area
caption: Everything the chat remembers about you, in one place.
```

**Walkthrough.** You write "show amounts in thousands from now on". Under the answer a line offers **Remember for next time**; you press **Save**. From your next conversation answers use thousands, and the note sits under **Active** on **What Agnes remembers**.

## Who controls it {#controls}

- **You** see the collections, memory domains and document facts granted to one of your groups. If something is missing, it may not be granted to you; ask your admin.
- **An agent** works within its owner's access, narrowed further by its scope, which can name the domains and collections it may use.
- **Admins** create memory domains and items, mark items Required, review proposals, and grant domains and collections to groups. Collection owners can also share a collection with groups they belong to.
- **Domain curators**, people with a curation grant for a domain, can decide proposals in that domain without being admins.
- **Your own choices:** opt in or out of memory mining, switch personal memory off, start a conversation without memory, or type `/agnes-private` in Claude Code so a session is never uploaded.
- **Worth knowing:** admins can read transcripts on their instance, and opting out of memory mining does not stop the separate pickup of corrections. See [Governance, privacy and cost](p10-governance).

---

*Below: for builders*

## How it works {#how}

```diagram
title: Where company knowledge comes from
kind: layers
nodes: Conversations; Admins and curators; Uploaded files; SharePoint; Memory domains (knowledge items); Collections (documents, chunks); Knowledge graph (claims)
edges: Conversations -> Memory domains: proposals, reviewed; Admins and curators -> Memory domains: add, approve, mark Required; Uploaded files -> Collections: upload; SharePoint -> Collections: crawl, convert, optional pseudonymize; Collections -> Knowledge graph: claims with verbatim quotes
caption: Knowledge is reviewed or permission-checked on the way in.
```

```diagram
title: Where company knowledge goes
kind: layers
nodes: Memory domains (knowledge items); Agent notebooks and personal notes; Collections (documents, chunks); Knowledge graph (claims); Session start; Search on demand; Web chat / Claude Code / agents / MCP clients
edges: Memory domains -> Session start: required and approved items; Agent notebooks and personal notes -> Session start: active notes; Collections -> Search on demand: hybrid search; Knowledge graph -> Search on demand: facts with evidence; Session start -> Web chat / Claude Code / agents / MCP clients: context; Search on demand -> Web chat / Claude Code / agents / MCP clients: tool calls
caption: On the way out, knowledge is filtered per caller.
```

**Two memory stores.** *Corporate memory* holds the organization's knowledge items, grouped into domains and granted to groups as Automatic (the domain always reaches the group's workspaces and agents) or Optional (a person adds it). Separately, an admin marks single items **Required**, the word the business half uses. At session start the agent's workspace receives the Required items plus other approved items according to the instance's setup; in Claude Code, `agnes pull` writes them as rules that load at session start. Where a personal note and corporate knowledge disagree on a business rule, corporate knowledge wins. *Notebooks* hold notes for one agent and its person; personal chat memory is the notebook of a person's default agent (switch `chat_user_memory`, off by default, Postgres only).

**Two generations of corporate memory.** The current pipeline picks up candidate items from conversations (corrections in transcripts, the `CLAUDE.local.md` collector, memory mining) for an admin to review. A rebuilt corporate memory sits behind `corporate_memory_v2` (off by default, Postgres only, needs `session_analysis`). Its first stage, M2a, is shipped: session analysis records *memory signals* (moments where people teach, correct or miss knowledge, each with a verbatim quote), approved items keep a full revision history, and proposals go through one review queue for admins and domain curators. Not shipped: M2b, the improvement agent that turns signals into proposals; M3, delivery of the new items to agents and to `knowledge_search`; M4, memory checks. While `corporate_memory_v2` is on, the earlier pickup pipelines, memory mining included, do not run.

**Memory mining in detail.** Consent is per person (`/me/memory-mining`, off until opted in). Nothing runs on a schedule: an admin presses **Run memory mining** on the suggestions moderation page (`POST /api/admin/memory-mining/run`). The run skips people who already have a pending proposal, drops a candidate that looks like personal data, and files the rest as corporate-memory suggestions for review. The extraction step is a placeholder today (one "Session insights" proposal per opted-in person). With `corporate_memory_v2` on, the run returns zero candidates.

**Documents** are split into chunks searched with keyword plus semantic scoring; without the embeddings component the response says `"retrieval": "lexical_only"`. Every search covers only collections the caller may read, and an empty result reports how many were searched, so "no access" and "no match" can be told apart.

**The knowledge graph** (switch `graph`, Postgres only) is filled by claim extraction: a model reads a document against an ontology and returns claims with quotes. A claim is kept only if its quote is found verbatim. Facts are computed per caller from the claims that caller may read. For SharePoint documents this stage is `extraction_facts`, off by default because it spends model tokens per document.

**SharePoint** (switch `sharepoint`) crawls through the Microsoft Graph change feed, converts to text, optionally pseudonymizes per folder, ingests into collections and, optionally, extracts claims. An on-demand folder reindex is refused with `ANONYMIZED_SCOPE` when every scope feeding the collection is pseudonymized, and with a permission error when the caller cannot read every collection the folder feeds.

## Build on it {#build}

### Complete example: search one collection

**Prerequisites:** a personal access token created at `/me/profile` (**Personal Authentication Tokens**) and exported as `AGNES_TOKEN`, and the id of a collection you can read (`agnes collections list`).

```bash
curl -H "Authorization: Bearer $AGNES_TOKEN" \
  "https://<your-agnes>/api/collections/search?q=termination%20clause&k=5&corpus_id=<collection-id>"
```

**Expected result:** `{"results": [...], "retrieval": "hybrid"}`. Each result carries `corpus_id`, `file_id`, `filename`, the matching `text` and a `score`. The same search from the CLI is `agnes collections search "termination clause" --collection <collection-id>`.

**Typical errors:**
- `{"results": [], "searched_collections": 0, "hint": "..."}`: you can read no collection with that id. Ask for a grant, or drop `corpus_id`.
- `422` with `"error": "search_query_too_broad"`: the query has no usable word, or the scan hit its candidate limit. Add a specific term or narrow to one collection.

### Reference

**REST:** `GET /api/knowledge/search?q=&k=` (documents, knowledge, definitions, glossary, tables in one call), `GET /api/memory/domains`, `POST /api/graph/search`, `GET /api/graph/{subject_id}/claims`, `GET /api/memory/proposals?status=` and `PATCH /api/memory/proposals/{proposal_id}` (rebuilt memory; admin or curator), `GET /api/v1/agents/{agent_id}/memories` (an agent's notebook, owner only).

**CLI:**

```bash
agnes search "refund booking"
agnes collections upload <collection-id> ./policy.pdf
agnes collections reindex-folder <collection> "Projects/Aurora" --wait
agnes graph search engagement aurora
agnes graph claims <subject-id>
agnes agent memory list <agent-slug>
agnes admin memory proposals list
agnes admin memory signals list
```

**MCP tools:** `knowledge_search`, `collections_list`, `collections_search`, `collection_get`, `collection_file_read`, `collection_folder_reindex`, `graph_search`, `graph_neighbors`, `graph_edges`, `graph_claims`, `graph_type_map`, `graph_facets`, `glossary_search`.

## Extend it {#extend}

- **Your own claim producer.** An external pipeline posts claims, each with its document and verbatim quote, to `POST /api/graph/ingest` (scheduler token or admin). Claims whose quote is not in the document are rejected; claims for a document that is not ready yet are deferred.
- **Your own ontology.** The graph's types and relationships are configurable per instance; the repository's `ontology-building` skill helps author one and test it on a sample.
- **More document sources.** Other systems can feed an upload collection through `POST /api/collections` and `POST /api/collections/{collection_id}/files`. A SharePoint-fed collection accepts no uploads.
- **Knowledge in agents.** An agent's scope can name the memory domains and collections it may use.

## What's next {#next}

Designed, not available yet:

- **Rebuilt corporate memory, next stages:** the improvement agent that groups signals and drafts proposals (M2b), delivery of approved items to agents and `knowledge_search` (M3), and automated memory checks (M4), the only path by which an automatic approval policy could apply. Until then every proposal waits for a person.
- **Memory benchmarks:** running public long-term-memory benchmarks against Agnes, starting with personal chat memory, so each memory change can be measured. Design awaiting review.

## Learn more {#more}

- User docs: *Knowledge and memory* (`/documentation/corporate-memory`), *What the chat remembers about you* (`/documentation/chat-memory`), *Privacy and your data* (`/documentation/privacy-and-your-data`), *Finding and adding data* (`/documentation/finding-data`).
- Related pages: [Chat with Agnes](p01-ask-agnes), [Company data and access](p02-trusted-data), [Metrics and business definitions](p03-trusted-numbers), [Agents that work for you](p05-agents), [Governance, privacy and cost](p10-governance), [Technical deep dive](t-technical-deep-dive).

<!-- sources: docs/product/product-pages/REVISION-1.md; docs/product/product-pages/research/astra-review-1.md; app/user_docs/corporate-memory.md; app/user_docs/chat-memory.md; app/user_docs/privacy-and-your-data.md; docs/corporate-memory-v2.md (out-of-scope section); app/switches.py (graph, sharepoint, extraction_facts, chat_user_memory, corporate_memory_v2, agent_profiles); app/instance_config.py (get_memory_config, legacy_corporate_memory_enabled); app/api/memory_mining.py (run_mining, consent); web/src/routes/admin/studio/suggestions.tsx (Run memory mining); app/web/templates/_app_rail.html:1032 (account menu "What Agnes remembers"); web/spa-routes.json (/me/memories, /me/memory-mining); connectors/sharepoint/folder_reindex.py:275-300 (ANONYMIZED_SCOPE, FORBIDDEN); app/api/collections.py:454-620 (search params, empty-result hint, 422 search_query_too_broad); src/ingest/retrieval.py:945 (result fields); app/api/knowledge_search.py; app/api/memory_review.py; app/api/memory_signals.py; app/api/graph.py; cli/commands/collections.py; cli/commands/memory_admin.py; cli/commands/admin.py:62; app/api/mcp/foundation_tools.py; docs/superpowers/specs/2026-10-08-memory-benchmarks-design.md -->
