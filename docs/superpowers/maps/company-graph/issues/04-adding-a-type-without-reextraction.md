# 04 — How does adding a type avoid re-extracting everything?

Type: research
Status: resolved
Blocked by: —

## Question

Spec §11: a new type after the first full run means re-extraction at LLM prices, and any
prompt change makes every file stale. Which routes are unaffected, and can extraction be
limited to the documents a new type could plausibly touch?

Check: what actually marks a file stale, whether staleness can be per type rather than per
prompt, and whether records and declared claims can be re-read for free. Expected answer for
the record route is yes; prove it.

## Answer

**The record route is unaffected, as expected. Extraction is worse than the spec says: any ontology edit, not just a
new type, marks every document for re-extraction.** That includes adding an attribute, which the admin page and the
skill both call free. Staleness is not per type today, and it can be made safer without much work.

**Update (4 Nov).** https://github.com/keboola/agnes-the-ai-analyst/pull/6508 fixed this after the answer below was written. An
ontology edit no longer marks a document stale, and the model and fingerprint are only compared in a run an admin starts. That
run, a re-read, covers every document, or a trial covers the documents it names. The rest of this answer describes main as it
was at `2dd0c9305c`.

### What was read and run

Read on `origin/main` at `2dd0c9305c`: spec §6, §7.2, §11; `connectors/sharepoint/facts_extraction.py`
(`_ontology_models`, `build_system_prompt`, `_plan_documents`, `maybe_run_after_crawl`, the pending count);
`facts_ledger.py` (`is_up_to_date`); `facts_prompt.py` (`prompt_fingerprint`); `facts_ontology.py` (`render_ontology`);
`.claude/skills/ontology-building/SKILL.md`; `web/src/features/admin-ontology/sections.tsx`.

Run: one throwaway script, kept out of the repository, calling the real `render_ontology` on an invented ontology. It
used no LLM, database or instance. No extraction ran, so nothing here measures what a real pass would cost or find.

### What marks a file stale

`is_up_to_date` compares a document's ledger entry on four things: content hash, model, document date and
`prompt_fingerprint`. The fingerprint is a hash of the whole system prompt, which holds the rules plus
`render_ontology` over every semantic model carrying the `ontology_node_type:` marker. `render_ontology` writes out
type names, descriptions, attribute names, relationship notes and rule lines.

The script hashed the rendered prompt before and after each edit:

| Edit | Fingerprint changes? |
|---|---|
| Nothing | No |
| Attribute added | **Yes** |
| A type's description reworded | **Yes** |
| A rule line added | **Yes** |
| A second ontology model added | **Yes** |

The prompt is built once per run, so every document on every SharePoint connection fails the check on the next pass.
The pass runs after each crawl where `extraction.facts.enabled` and `graph.enabled` are on. I found no document cap or
spend cap in the planner, and the LLM cache key includes the fingerprint, so the cache misses too. At the map's figure
of $0.02 to $0.05 per document, one such edit on a large instance could cost thousands of dollars.

Two surfaces say otherwise. The admin ontology page says "Attribute = free — picked up on the next document processed,
nothing is re-read", and the skill says the same. Spec §11 says "an attribute is free". The code disagrees with all
three. The Knowledge Graph Coordinator has been told, because this affects instances running today.

### What this means for the core ontology

**The core must not carry the `ontology_node_type:` marker.** If it did, shipping it would change the fingerprint on
every instance with extraction on, and start a full re-extraction with no one having asked for it. So the core lives
in its own definition, and record claims are checked against that. Extraction only ever sees a core type if an admin
adds it to a company model on purpose, which is then a priced decision.

### Per route

| Route | Adding a type | Why |
|---|---|---|
| Record | Free | No model call and no fingerprint. Claims come from source fields, so a new relationship is a code change plus one sweep ([ticket 09](09-maintenance-per-route.md)). |
| Entity list | Free | Changing the list re-matches names against stored text with no model call. |
| Memory | Free | The item's stored `entities` are re-read, as [ticket 11](11-source-readers-for-remaining-kinds.md) found them filled on 17 of 18. |
| Declared | **Not free, and accepted** | An off-ontology declaration is rejected and not stored, so a later type cannot apply to it. The next publish can declare it again, at the agent's token cost. Claims already stored are not touched. |
| Extracted | Priced | See below. |

### How to limit extraction

Recommended changes, for the build to pick up. None is tested, since testing them needs paid runs:

1. **An ontology edit stops marking documents stale.** An attribute or wording change reaches the next document
   processed anyway, which is what the page already promises. The ledger keeps its content and model checks. A prompt
   change that really should re-extract becomes an explicit run.
2. **A new type is an explicit run an admin starts**, with the document count and cost shown first. The admin page has
   an estimate today, marked as a placeholder.
3. **That run asks only about the new type.** A narrowed prompt sends only what the type needs, and results must
   arrive in union mode. `full_documents` mode would delete every other claim on the document (spec §7.2).
4. **Candidates are chosen first, for free.** Search stored chunks for the type's name, its glossary synonyms and any
   entity-list names, and only send matches. How much this misses is **unmeasured**. A sample of non-matching
   documents should be extracted once and compared before anyone relies on it, and that is a paid run for Jordan to
   approve.

Per-type staleness then needs little more than the ledger recording which types a document has been asked about.

### What this does not settle

- Whether the narrowed prompt finds as much as the full one.
- Changing the prompt's rules, as opposed to the ontology. Item 1 leaves that to an explicit run, and the owner of
  extraction quality may want it otherwise.
