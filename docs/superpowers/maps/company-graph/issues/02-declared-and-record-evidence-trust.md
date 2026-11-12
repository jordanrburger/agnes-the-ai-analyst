# 02 — Does the verbatim gate apply to declared and record evidence, and how do we stop declared claims poisoning the graph?

Type: research
Status: resolved
Blocked by: 01

## Question

Spec §8's gate checks a quote against document chunks or stored identity strings. An
anchor has no chunks. What does "verbatim" mean for a record, and for an author's
declaration?

Decide:

- What a quote is on each route (a stored field of the record? the artifact's own text?).
- How author-declared claims are labelled, on every surface.
- How to contain a bad author. Today only admins can ingest. Declared claims let any
  approved publisher attach claims to an existing entity, and the latest document date
  wins an attribute (spec §4), so one artifact could overwrite a value other people read.
- Prompt injection through a published artifact, where the content is author-controlled
  and later reaches an agent as a quote.
- Artifacts with viewer-mode live data, where each reader sees different content. Only
  static content can be evidence.
- Copies: an artifact built from a restricted document (#4063, ninth case).

## Answer

**Recommendation: ship the declared route, but second and in a narrow form.** A declared
claim can only say "this artifact is about that entity". It carries no attributes, and it
cannot connect two other entities. This is a recommendation; the scope limit is Jordan's
call, because his example was "entities and connections".

**Update (Jordan, 4 Nov).** "About" links keep this limit and come right after organisations (ticket 10). They need
artifact anchors and organisation nodes to point at, so they can't come before the record route. Two parts are proposed
and not built:

- **Match ordinary keywords against the entity list in the reconcile sweep.** The ontology lists only kinds of things, so
  an agent can't pick an entity from it, and keywords are public lower-case topics, so entities shouldn't be written into
  them. On the internal instance, about 630 of 1,010 artifacts look migrated (matched on a tag or keyword), and all of
  those have keywords, so this may cover most of the backfill for free. Keyword quality is untested, so this gets tested
  first.
- **An optional entity ID from the agent, for ambiguous names.** Matching can't separate a customer from a vendor with the
  same name, and the vendor may not be on the list, so ticket 05's "two rows match" rule wouldn't catch it.

How a page maps to an anchor is an open question with the artifact pages work. The proposal is one anchor per artifact,
quote checks per page version, and a trashed page dropping its claims. That differs from a trashed artifact, whose claims
stay in place for a restore (ticket 09), because a read check on a shared anchor can't hide one page. So the sweep removes
a trashed page's claims and writes them again if the page is restored, which costs no LLM call because they're rebuilt from
the page's keywords and text. An entity ID the agent passed would have to be stored with the page's version to survive
this.

Page keywords reached `main` on 5 Nov through #6675 (`artifact_page_versions.keywords`, migration `0485_artifact_page_metadata`),
so a subpage with no keywords gets no links. Text alone doesn't start a match, because that brings back the namesake problem
above.

**Keyword test (9 Nov, TEAG-1539): too poor to build on as proposed.** Read-only, on the 819 artifacts one internal credential can
read, against the CRM account table (6,990 rows) as a candidate list, judged by hand by one reader. Pages couldn't be measured,
because `artifact_knowledge_spaces` is off on internal.

- **Coverage:** 753 artifacts have head keywords, but only 45 match any row, because keywords are topics rather than companies. Only
  8 artifacts, 1% of the 819, get a link that's right for "about this customer". So this would not cover most of the backfill.
- **Precision:** among keywords matching exactly one row, with the name's capitals kept in the quote check, 21 links are written:
  9 about this customer (43%), 18 the right company (86%), and 3 namesakes (14%). The other 9 right-company links name a company used
  as a technology or competitor. Quote checks don't stop that, because the name really is in the text.
- **Recall:** about 26% of about 35 keyword uses that name a listed company link correctly.
- **Best keyword-only version:** a hand-curated list gives 7 of 7 right, on only 6 artifacts (0.7%).
- **The optional entity ID** isn't needed for ambiguity on this sample. It's the only thing that could separate "about this customer"
  from "uses this technology", and it would reach new publishes only.

**Text test (9 Nov, same sample and list).** #6833's conservative mention rule over head title and text, with no keyword filter,
writes 366 links on 175 artifacts (21%). About 95% name the right company and about 5% are namesakes or the wrong row, so namesakes
are less of a problem than this ticket assumed. But only 2.5% of the links are to artifacts mainly about that customer. About 46% name
a tool or vendor that's also a CRM account, about 28% are list entries, and about 18% are passing mentions. Recall on 36 known
keyword-named uses is 14%. It also has failure modes of its own: inline base64 images, a lower-case row name matching inside URLs,
and a legal-form match picking the wrong company. These figures are by class for the 10 biggest vendor names, not exact.

So this answers "which artifacts mention this company?", not "which are about it?". The customer question in ticket 10 can't rest
on either route as an "about" link.

**Ruling (Jordan, 9 Nov): "about" links are replaced by artifact mentions of organisations, labelled as mentions,** after a read-only
measurement on the curated entity list (ticket 05). Nothing is built until that's back. It reverses this ticket's "text alone
doesn't start a match" for this one use, because namesakes turned out to be 2 to 5% under the conservative rule. Graph tool results
are marked untrusted on MCP (`protect_graph_content`), and the same marking and directive scan apply to these claims.

Some connections need no declaring. An artifact's data queries already name the tables it
reads (`Manifest.queries`, used by `ArtifactsService.tables_unreadable_by`), so those links can
come from the record route with no author trust and no tokens. They are rare, though:
[ticket 11](11-source-readers-for-remaining-kinds.md) found them on 16 of 989 artifacts on the
internal instance. So they do not replace this route. Ticket 11 also proposes a cheaper
candidate, matching existing keywords against an entity list.

### What was read

Spec §4, §7.2, §8 to §8.4; `src/artifacts/agent_access.py` (`fence_untrusted`, `agent_text`);
`src/mcp_tooling.py` (`protect_knowledge_content`); `graph_claims` and `graph_search` in
`app/api/mcp/foundation_tools.py`; `app/api/graph.py` (ingest gate);
`src/artifacts/viewer_authors.py`; `src/knowledge_directive_scan.py`;
`docs/corporate-memory-v2.md`; `docs/artifacts.md`. Nothing here was run. No attack was
attempted.

### What the gate proves

The gate proves a quote appears in the source. It does not prove the statement is true
(spec §8, limit 1). For a declaration the limit is sharper: the author wrote both the text
and the quote, so passing proves only that the artifact says it. The gate still matters,
because it stops a claim that no reader of the artifact could see or check.

### Quote and label per route

| Route | Quote | Gate | Label |
|---|---|---|---|
| Record | A whole field value Agnes read itself, such as a metric's description. | Equality against the server-read field, as in §8.2. Never a substring, never a value supplied on the wire. The §8.4 floor applies. | `record` |
| Declared, artifact | A span of that version's text, extracted on the server (`agent_text`). | Substring against that text, at publish, plus the §8.4 floor. A failure rejects the claim and the publish still succeeds. | `declared by <publisher>`, plus the agent when one published |
| Memory | The statement of an active item. | Equality against the current revision. | `memory`, with its existing review state |
| Extracted | As today. | As today. | `extracted` |

The label needs no new column, because the anchor's collection gives the kind. Each claim
payload should carry it on REST, CLI, MCP and the web page (rule 8), with the word agreed in
`GLOSSARY.md` (rule 17).

Memory entries should be written when an item becomes active, not at capture, so a claim
inherits the review an item has passed. Retiring the item removes them (ticket 09).

### Containing a bad author

Publishing an artifact has no admin gate, while `POST /api/graph/ingest` is
`require_admin`. So this route is a real widening, and limits have to replace the gate:

| Risk | Limit |
|---|---|
| One artifact overwrites a value others read. Latest `document_date` wins an attribute, and the author would control both. | No attributes on declared claims. The date comes from the server's version timestamp. |
| A false statement about two other entities ("A is owned by B"). | Only edges rooted at the artifact's own node. Entity-to-entity waits, and if it comes, it follows the approved-author pattern: `version_author_approved`, checked on every read. |
| Inventing types, or flooding the graph. | Types must exist in the published ontology, using the same off-ontology rejection as extraction. A cap per version and per publisher per day. |
| Learning that a restricted entity exists from how a declaration resolves. | The publish response never says whether a name matched an existing entity. Rejections are counted, not itemised. |
| A declaration reaching more people than the content does. | None added. Under ticket 01 a claim is readable exactly when the artifact is, so a declaration discloses nothing the artifact does not already show. |
| A name reaching a reader from someone else's artifact. | Ticket 01 condition 3: names follow the file. |
| Viewer-mode live data, where readers see different rows. | Quotes must be in the version's static text, and a value that only appears after a query cannot pass. |
| Hidden HTML text used as evidence no reader sees. `text_of_html` removes only script and style content, so text hidden by CSS passes the gate, and a server cannot reliably tell what CSS hides. | Accepted for this narrow form: the worst result is a false "about" edge, seen only by that artifact's readers. Entity-to-entity claims must not rest on HTML text. |
| Copies of restricted documents (#4063). | No new exposure, for the reason above, but the gap stays open and the author stays responsible. |

**Undo needs no review queue.** A `wrong` correction removes one subject, deleting an anchor
removes one artifact's claims by the existing cascade, and turning off the rollout switch
drops the arm so every declared claim is hidden with no data change. Per-claim human review
is deliberately not proposed: it would not be read at any volume.

### Prompt injection: a gap that exists today

`graph_claims` returns `compact_listing(...)`, with no `untrusted` flag and no fence around
quotes. Knowledge search and file reads do mark theirs (`protect_knowledge_content`), and
artifact reads use `fence_untrusted`. In `foundation_tools.py` every call to the protect helper
sits before the first graph tool. So a poisoned document can already place instructions in a
quote that an agent reads unmarked. This comes from reading the code; no such attack was run.

Fix this first, whatever happens to the declared route: mark every graph tool result as
untrusted, and fence quotes, names and attribute values. Treat record text the same way, since
metric descriptions and plugin metadata are authored too (rule 6).

The directive scan is not enough on its own. By its own docstring it is a signal, not a gate,
and it is tuned for precision. Use it to reject a flagged declared quote, since no person
reviews these, and rely on the marking for the rest. Graph facts are not distributed (spec §2),
so declared text never reaches `.claude/rules` through the graph.

### Preconditions

1. Ticket 01's conditions, including #4341.
2. Graph tool results marked untrusted.
3. Ticket 08 on token cost. A person publishing has no agent, so declarations only come from
   agents, and each costs output tokens. Those people still get the record route.

### What this does not settle

- Whether declared claims are worth their tokens. That depends on ticket 07.
- A false "about" edge is still possible. It is low harm, reaches only the artifact's readers and
  carries a label, but it can skew any ranking built on edge counts.
- The caps' numbers, which belong to ticket 08.
