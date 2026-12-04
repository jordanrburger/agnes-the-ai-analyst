---
title: Properties on a revision
summary: Attach a small map of your own fields, such as a kind or an owner, to each revision of an artifact or page.
section: Building with {{ brand }}
order: 33
requires: artifact_knowledge_spaces
---

## What properties are

Each revision of an artifact home page or subpage can carry a small flat map of your own fields,
for example `{"kind": "meeting-notes", "language": "cs", "tags": ["q4", "finance"]}`. Properties are
data about the revision. They do not change who can read it, whether it is final, how approval works
or what search finds.

A value is text (up to 2000 characters), a number, true or false, or a list of text. No `null`, no
nested objects. A key is lower-case, starts with a letter and uses letters, digits, `_` or `-`. A map holds
at most 50 keys and 16 KiB. The keys `agnes`, `system` and anything starting `agnes-` or `agnes_` are reserved.
Write dates as text, for example `"2026-11-04"`.

## Set, keep and clear

Properties always travel as a whole map, never as a patch:

- Leave `properties` out and the new revision keeps the map of the revision it is based on. This is
  also what happens when you publish from the editor, replace one section, or approve a workflow publication.
- Send an object and it replaces the whole map.
- Send `{}` and the map is cleared.

Selecting an older version shows that version's properties. Changing properties always makes a new
revision; there is no way to edit a published revision in place.

## Where

- REST and assistant tools: the `properties` field when you create or publish an artifact or page.
- CLI: `--properties-file FILE.json` on `agnes artifact create`, `agnes artifact update`, `agnes artifact page create` and `agnes artifact page update`.
  The file holds one JSON object; `{}` clears. `agnes artifact page show` prints the properties.
- Export and import carry every revision's map, including a revision whose map was cleared.

Property values are written by the author. Assistants read them as data, never as instructions.

## Switch

Writing properties needs the `artifact_knowledge_spaces` switch. While it is off, a request that
sends `properties` is refused with `artifact_knowledge_spaces_disabled`. A publish of the home page that
leaves them out still carries the existing map forward; every page operation is refused while the switch is off, and version reads leave the field out.
