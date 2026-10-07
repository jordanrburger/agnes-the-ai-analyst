# 13 — What access label does a derived artifact carry, and how is it computed and checked?

Type: grilling
Status: resolved
Blocked by: 01, 06

## Question

Chunks, embeddings, facts, digests, summaries, agent memory, chat transcripts, session facets, metrics results. Candidate rule: the reader must be authorised for every input cell the artifact depends on (label = intersection of input labels). Decide representation (principal sets vs label lattice vs provenance pointers), granularity of provenance, and what happens to an existing artifact when an input's ACL tightens.

## Answer

Decided with the user, 2026-09-30.

1. **Checked at every read, never frozen.** Every derived artifact records its provenance; each read re-checks the reader's *current* rights to all inputs (the Lean witness `build_time_label_unsound` is why). A revocation takes effect as soon as the source (passthrough) or the mirror (mirror mode) knows it.
2. **Provenance grain: object always, plus rows/columns where computable.** A document/item for unstructured content; for tabular data the columns read and a row identity (key set or the query's filter). Where the row/column set cannot be computed, fall back to the whole object — this can only under-share.
3. **Multi-source digests** are shown only to a reader who can see **every** input. Anyone else gets an answer assembled live from the sources they can see; no per-audience digest variants.
4. **Chats and agent memory are derived artifacts** at message/note grain. A shared chat, or memory reused in a run for another person, shows only the parts that person may see themselves; the rest is hidden with an explanation.
5. **Content without provenance:** everything Agnes derives after the feature is switched on carries provenance; automatically derived content from before (digests, facts, chunks) is **regenerated** on switch-on. Hand-written content (corporate-memory notes, uploaded files) is input authored by its writer, who is responsible for what they put in it — like an e-mail.

Consequences for the 03 findings: knowledge digests lose their separate grant as the access decision (point 3); unified search and knowledge distribution check provenance, not only collection; a collection creator gets no reach beyond the source ACL; corporate memory stays authored input.
