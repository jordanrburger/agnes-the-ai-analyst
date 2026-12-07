---
title: Build the ontology
summary: The six steps of the guided ontology builder, what each one costs, and what publishing changes.
section: For admins
order: 44
audience: admin
---

The ontology is the list of things and connections {{ brand }} looks for in your
documents. You build it on the [Ontology builder](/admin/ontology) page from your
own documents. Your work is saved to a draft as you go, and nothing is live until
you publish.

## The six steps

| Step | What you do | What it costs |
| --- | --- | --- |
| 1. Goal | Write the questions the ontology has to answer, or pick examples. | Nothing |
| 2. Sample | Pick a collection, take the suggested documents and adjust them. | Nothing |
| 3. Proposal | Let the model draft types from the sample. | One model call over up to 12 documents, from the daily extraction cap |
| 4. Review | Accept, rename, merge or drop each type. | Nothing |
| 5. Test | Try the types on one document and tick the questions the result answers. | One model call per test |
| 6. Publish | Name the ontology and publish it. | Publishing itself calls no model |

Use **Continue** and **Back** to move between steps in any order.

## Drafted without asking

An instance with `features.ontology_auto_proposal` on checks once an hour for
newly imported documents and calls the model at most once a day.

- With no draft that has types it fills a draft of its own, never one you
  started. Review, test and publish it as usual; nothing is published for you.
- It reads a sample of up to 12 of the documents that are new since its last
  check, not every one of them.
- With a draft that has types it only **suggests** missing ones. They wait in
  **Suggested** on the Review step. **Add** puts a type into
  the draft as done, where you can still rename or edit it. **Dismiss** takes it off the list, and its
  name is not suggested again; **Undo** in the message that follows puts it back. A suggested
  relationship is listed only while both entity types it connects are in the draft or are
  suggested too, so dismissing or dropping an entity type hides its relationships until you
  bring the entity back. Your own edits are never overwritten.
- It reads only collections shared with everyone in the workspace, because
  every admin sees the types it writes. Private and group-only collections,
  managed document sources and, where SharePoint permissions are enforced per
  document, SharePoint files are left out. Types already written stay if a
  collection is unshared later.
- It spends from the same daily cap as claim extraction
  (`extraction.facts.daily_spend_cap_usd`, $50 when unset). With the cap
  reached, off or set to 0, it does not run.

## The words

The **?** button beside the page title explains each word in one sentence:
entity type, relationship type, attribute, controlled vocabulary, convention,
and why a new type costs more than a new attribute.

## Reviewing types

Counters switch between **Suggested**, **To review** and **Done**. Types waiting for you are cards, three at a time;
**Show next** brings more. A handled type moves to the compact **Done** list below. Each type has its description, an example quote from your documents,
**what we store about it** (its attributes) and its **allowed values**.

- **Accept** marks a type as reviewed. Publishing includes every type in the
  draft, reviewed or not, and tells you how many are still to review.
- **Rename or edit** changes the name, the description and what is stored.
  Renaming an entity type keeps the relationships that use it.
- **Merge** folds one type into another. For entity types, the old name becomes
  another name of the remaining type and its relationships move there.
- **Drop** removes a type, and for an entity type the relationships that used it.
  **Undo** in the message that confirms the drop brings back their definitions and saved examples, including quotes only another editor can read. A relationship whose endpoint was removed in the meantime stays dropped.

An example quote appears only when it was found word for word in a sampled
document, and only to people who can read that document. The document name
under the quote opens that file in the Library. The link opens the whole file,
not the passage.

## Testing and price

A test shows what would be extracted from one document and what had no home in
the ontology. The price estimate counts the documents in the sampled collections
and uses the average cost per document on your instance over the last 30 days.
With no such history it says there is no estimate.

## What publishing changes

- **New and changed documents** use the published ontology the next time they are
  read, when claim extraction is on.
- **Documents already read**: a document the model found nothing in is read again
  by the next normal extraction pass after the ontology changes, while claim
  extraction is on. Every other one stays as it is. On a SharePoint source it
  changes when an admin starts a re-read; the page shows how many were read there
  and the estimated cost. Uploaded Collections cannot be re-read yet: any other
  document there gets the new ontology only after its content changes and an
  extraction runs, and uploads are not counted.
- **Search** picks up the new names at once, without a re-read, when the
  [ontology search map](/documentation/ontology-search-map) is on.

## Advanced

The collapsed **Advanced** section at the bottom imports a finished ontology file
(YAML), lists what the import could not place, and shows the draft's types as
JSON. Publishing turns them into a semantic model and writes a relationship
type's optional evidence rule into its description. Importing over a draft that
has types asks first.
