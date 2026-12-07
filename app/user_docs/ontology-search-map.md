---
title: How the ontology helps search
summary: How a saved ontology adds the other names of a thing to a document search, what the agent sees, and what it never changes.
section: For admins
order: 45
audience: admin
---

People name the same thing differently. A question asks for the "service", the
document says "application" or "component". With the ontology search setting on,
{{ brand }} reads the [ontology](/admin/ontology) you saved and uses its other
names of a thing when it searches your documents.

## Where it comes from

On the [Ontology builder](/admin/ontology) page each entity type can carry other
names (**Also called** on its card, or `synonyms: [component, application,
system]` in an imported file). Publishing the ontology is the only step: nothing
is re-read and nothing is embedded again. A published change reaches the next
search within about ten seconds. See [Build the ontology](/documentation/ontology-builder).

## What happens to a question

1. The question is checked against the entity types you can read and their other
   names. A question that names none is searched exactly as before.
2. When it names one, the other names of that type are added to the search. A
   document that uses another name is then found and ranked with the rest.
3. The search answer lists the terms it added (`ontology_terms` in the API and
   MCP answer), so you and the agent can see why a document came up.
4. The question's meaning (its embedding) is taken from your original words, not
   from the added names.

## What the agent sees

- The workspace prompt starts with the vocabulary: each type with its other
  names, at most 12 types and 4 names each. A custom prompt shows it only if its
  author adds the line.
- `glossary_search` (and `agnes glossary search`) finds an entity type by one of
  its other names.
- Both read only the ontologies the person or agent can read.

## What it does not do

- It stores nothing per passage and never changes how documents are indexed.
- It does not understand word endings: a Czech question in another case does not
  gain a match from the ontology (the meaning-based part of the search already
  covers most of it).
- A name that appears only in a file name is not widened.
- It is not the claim extraction. Claims are read from documents by the model
  under the ontology as before, and that stays off unless you switch it on.

## Who gets it

The map uses only the ontologies the person asking can read. Chat does not count
admin rights, so an admin gets nothing there either until the ontology's semantic
model is granted to one of their groups or linked to a data package they have.

## Turning it off

**Search Collections with the ontology's synonyms** in Instance settings
(Knowledge Graph) is on by default. Off: search and the prompt ignore the
ontology.

## Tips

- Give every entity type the names people actually use, in each language your
  documents use.
- Keep one name for one type. A name shared by two types adds noise to both.
- Check the effect on a few real questions: `agnes collections search "<question>"
  --json` shows `ontology_terms`.
