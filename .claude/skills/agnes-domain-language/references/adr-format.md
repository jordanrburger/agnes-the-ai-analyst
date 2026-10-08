# ADR format

ADRs live in `docs/adr/`, numbered sequentially: `0001-slug.md`,
`0002-slug.md`, … Scan the directory for the highest number and add one.

`docs/` is excluded from the Docker image, so an ADR may name internal systems
and private repositories. A specific customer instance is still written
`<instance>`, and no secret ever appears.

Design specs under `docs/superpowers/specs/` are a different thing. A spec
describes how something is built. An ADR records one decision and why it was
made, briefly, so the next engineer does not "fix" something deliberate.

## Template

```md
# {Short title of the decision}

{1-3 sentences: the context, what we decided, and why.}
```

An ADR can be a single paragraph. Its value is in recording *that* a decision
was made and *why*, not in filling out sections.

## Optional sections

Include these only when they add something real:

- **`status` frontmatter** (`proposed | accepted | deprecated | superseded by
  ADR-NNNN`), when a decision is likely to be revisited.
- **Considered Options**, when the rejected alternatives are worth
  remembering.
- **Consequences**, when non-obvious downstream effects need calling out.

## What qualifies

All three must hold: **hard to reverse**, **surprising without context**,
**the result of a real trade-off**. Typical cases:

- Architectural shape, and integration patterns between areas.
- Technology choices that carry lock-in.
- Boundary and scope decisions, including explicit "no"s.
- Deliberate deviations from the obvious path, and constraints the code
  does not show.
- Naming decisions that go against an earlier spec or an obvious default.
  For example, [`0001`](../../../../docs/adr/0001-knowledge-graph-entity-and-node-vocabulary.md)
  reverses an earlier spec's choice of vocabulary.

If a decision is easy to reverse, skip the ADR: you'll just reverse it. If
it isn't surprising, nobody will wonder why.
