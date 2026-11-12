---
name: agnes-domain-language
description: Keep Agnes's domain language (root GLOSSARY.md) and its decision records (docs/adr/) current. Use when naming a new user-visible concept, table, API field, CLI verb, MCP tool, UI label or config key; when renaming or redefining one; when you notice two words used for one thing or one word used for two; or when asked to write or edit GLOSSARY.md or an ADR.
---

# Agnes domain language

`GLOSSARY.md` at the repo root is the one list of what Agnes's domain words
mean. This skill is the *active* discipline of keeping it right: challenging
terms, testing them against scenarios, and writing the result down the moment
it is decided. Merely reading the glossary to pick the right word is a habit,
not this skill. Use the skill when you are *changing* the language.

## When this applies

- You are about to give something users, admins or API callers will see a
  name: a table or column that surfaces in a payload, an API field, a CLI
  verb or flag, an MCP tool, a UI label, a config key, a doc heading.
- You are renaming or redefining an existing concept.
- You notice drift: two names for one concept, one name for two concepts, or
  code using a word the glossary lists under _Avoid_.

A purely internal identifier (a private helper, a local variable) is not a
domain term. Leave the glossary alone for it.

## The rules this glossary follows

1. **Industry language first.** Prefer the term the wider field uses for the
   concept (knowledge graphs, RBAC, data engineering, …) over a coinage.
   Check the literature when unsure. Invent only when nothing fits.
2. **No area claims a generic word.** Agnes is broad, so a term belonging to
   one area carries that area's qualifier: **Claim Extraction**, not
   "extraction"; **Graph Ingest**, not "ingest"; **Store Item**, not
   "entity". A bare generic word is reserved for when it really means the
   same thing everywhere.
3. **One concept, one word.** Pick the best term and list the others under
   _Avoid_. Be opinionated.
4. **No implementation detail.** No table names, column names, file paths,
   config keys or enum values in definitions. The glossary is not a spec
   and not a scratch pad. When the code disagrees with a definition, the
   definition stays; the disagreement becomes a fix in the same PR or a
   GitHub issue.
5. **Nothing half-built.** A term goes in when the concept exists as the
   domain intends it. Mark a planned concept _(not built yet)_ only when
   people already need to talk about it.

## During the work

### Read first

Read `GLOSSARY.md` before naming anything. Use its terms in code, docs,
UI text and PR descriptions, and never a word from an _Avoid_ list.

### Challenge against the glossary

When a term in the request or the code conflicts with the glossary, say so
immediately: "The glossary defines Claim as X, but this code uses it for Y.
Which is it?"

### Sharpen fuzzy language

When a word is vague or overloaded, propose a precise canonical term: "You
say 'run'. Do you mean a Crawl, a Claim Extraction Pass, or a Graph Ingest
Batch? Those are different things."

### Test with concrete scenarios

Stress-test relationships between concepts with specific invented cases
that probe the edges. Examples: two documents with the same date that
disagree; a reader holding only the higher of two tiers; an entity renamed
by its company. Make the boundaries precise.

### Cross-reference the code

When someone states how something works, check that the code agrees. For a
survey wider than one or two lookups, delegate it to a subagent and keep
only its conclusions. Surface contradictions: "The glossary says tiers are a
hierarchy, but visibility treats them as independent sets."

### Update GLOSSARY.md inline

Write a term down the moment it is resolved, in the same PR as the code that
introduces or renames it. Don't batch. Format:
[references/glossary-format.md](references/glossary-format.md).

### Record hard decisions as ADRs, sparingly

Write an ADR in `docs/adr/` only when all three hold:

1. **Hard to reverse:** changing your mind later costs something real.
2. **Surprising without context:** a future reader will wonder why.
3. **A real trade-off:** there were genuine alternatives, and you picked one
   for specific reasons.

Format: [references/adr-format.md](references/adr-format.md).

## Shipping note

`GLOSSARY.md` is a root-level file, so it ships in the Docker image to every
customer instance. The rule in `CONTRIBUTING.md` →
[Shipped content](../../../CONTRIBUTING.md#shipped-content) applies: no customer names, instances or brands, even in
examples. Use placeholders such as Acme or Contoso.
