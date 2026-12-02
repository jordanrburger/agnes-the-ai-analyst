---
title: Verified caveats and corrections in semantic models
summary: How admins add a reviewed caveat or correction to a semantic model that another system owns, and what you see when one applies.
section: Working with data
order: 25
requires: semantic_annotations
---

Many semantic models in {{ brand }} are kept in another system and copied in on a schedule. When an admin has verified that one of them is wrong or silent about something, such as a column whose values need a caveat or a description that is out of date, they can add a **semantic annotation**: a reviewed caveat or correction to one part of the model. The model's own source is not edited. {{ brand }} keeps the annotation alongside it and merges it into what everyone who can read the model receives.

## What you see

You don't need to do anything to get annotations. Anyone who can read a model gets the corrected version:

- the model's content on [Semantic layer](/semantic-layer), see [Metrics, definitions and the glossary](/documentation/metrics-and-definitions)
- what the agent reads when it looks up datasets, metrics and columns, so its answers take the caveat into account
- the model export and the local copy `agnes pull` keeps

A caveat is added to the existing notes for the agent. A correction replaces a description or a definition. A correction to a glossary term reaches only the readers of that model. It does not change the term in the glossary everyone sees.

When the source system later changes the text an annotation was written against, the annotation stops being served until an admin reviews it again. The source always wins on change.

### See which caveats and corrections apply

```bash
agnes semantic-model annotations <slug>          # the approved caveats and corrections this model carries
agnes semantic-model annotations <slug> --json
```

You can run this for any model you can read. The list is empty when nothing applies.

## For admins

Only admins submit and approve annotations, and nothing reaches a reader until an admin approves it with a note saying how the finding was checked. Agents cannot file one.

### Submit a finding

A finding targets one part of one model through an address, `<model id>#<path>/<attribute>`:

```bash
agnes admin semantic findings submit 'git/repo-a/retail#dataset:orders/field:status/ai_context' \
    --op append_caveat --text "'pending' also covers orders on hold." \
    --statement "Checked the order export: held orders are written as pending."
```

- `--op append_caveat` adds a caveat to an `ai_context`.
- `--op replace_text` replaces a `description`, a plain-text `ai_context` or a glossary `definition`.
- `--action update` or `--action retire`, with `--annotation <id>`, replaces or ends an existing annotation through the same review.

Text that states a count likely to go stale, such as "12 datasets", is refused.

### Approve it in the review queue

A finding opens a proposal in the memory review queue:

```bash
agnes admin memory proposals list --target semantic_model
agnes admin memory proposals show <proposal id>
agnes admin memory proposals approve <proposal id> --note "verified against the export"
```

`--note` is required to approve a finding. You can adjust the text while approving with `--text`.

### Review what was approved

```bash
agnes admin semantic annotations list [--model <id>] [--status ...]
agnes admin semantic annotations show <annotation id>
```

Each annotation shows the source text it was written against.

### Editing a model that carries annotations

`agnes semantic-model export <slug>` returns the document with annotations merged in. To edit the stored document and apply it back, start from `agnes semantic-model export <slug> --layer source`, which returns the stored document as the source sent it.

## Tips

- **Fix it at the source too.** An annotation fills the gap until the owning system is corrected. It is not a replacement for that fix.
- **Write the statement for the next reviewer.** Say what you checked and how, so whoever approves it, or revisits it after the source changes, can confirm it.
- **Keep caveats about one thing.** Several caveats can stand on the same attribute, so add a new one rather than packing unrelated points into one.
