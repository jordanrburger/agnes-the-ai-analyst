# GLOSSARY.md format

Agnes keeps one `GLOSSARY.md` at the repo root, grouped into one `##` section
per area of the product (Knowledge Graph, Collections, Store, …). There is no
multi-file glossary map. The code of one area is spread across `src/`,
`app/`, `cli/` and `connectors/`, so no directory could own a per-area file.

## Structure

```md
# Agnes

{Opening paragraph: the rules the whole glossary follows.}

## {Area}

{One or two sentences on what this area is.}

**Term**:
{One or two sentences: what it IS, not what it does.}
_Avoid_: Synonym, other synonym

### {Sub-area, when a natural cluster emerges}

**Planned Term** _(not built yet)_:
{Definition.}
_Avoid_: …
```

## Rules

- **Be opinionated.** When several words exist for one concept, pick the
  best and list the rest under `_Avoid_`. An `_Avoid_` entry may also name
  a misuse, e.g. `Using "fact" for a Node`.
- **Keep definitions tight.** One or two sentences, three at most when a
  rule is essential to the meaning (for example "a reader of a tier also
  sees everything below it").
- **Capitalise defined terms** when using them in other definitions, so a
  reader can tell a defined term from plain English.
- **Only domain terms.** General programming concepts (timeouts, retries,
  error types) don't belong, even when the code uses them heavily.
- **Qualify across areas.** When two areas use one word for different
  things, each defines its own qualified term, and each lists the bare word
  under `_Avoid_`. A standalone paragraph may spell out a near-miss between
  areas, as the glossary does for a semantic model's "relationship".
- **Place a term with the area that owns the concept**, not with the area
  where it was first noticed.
