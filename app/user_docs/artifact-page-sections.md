---
title: Edit one section of a page
summary: Read the outline of a Markdown page and replace one section of it, without sending the whole page.
section: Building with Agnes
order: 32
requires: artifact_knowledge_spaces
---

## What a section is

A Markdown page is split into sections at its headings. A section runs from its heading to the next
heading of the same or a higher level, so it includes its sub-sections. Text before the first heading is
the intro, a section of its own. A heading inside a code block or an HTML block is not a heading, and a
page written in HTML has no sections.

## Read and replace a section

On a subpage a reader may read the outline and sections. On the home page they need Editor access, the same as reading its retained source.

- `agnes artifact page outline <artifact> <page>` lists the sections with their ids and hashes.
- `agnes artifact page section <artifact> <page> <section-id>` reads one section and shows its hash.
- `agnes artifact page section-update <artifact> <page> <section-id> --markdown FILE --expected-sha256 HASH --base-version N`
  replaces it. The file holds the whole new section, starting with its own heading of the same level.

Your assistant does the same with the page outline and section tools. The edit creates a new full
revision of the page; everything outside the section stays exactly as it was, including line endings.
The hash you send must be the hash you read, so a section that someone else changed in the meantime is
refused with `section_conflict` instead of being overwritten. A section that only moved to another place
under the same parent can still be edited.

## Retrying

Send an `idempotency_key` (the command prints one when you leave it out). If the answer was lost,
repeating the call with the same key and the same text returns the revision the first call made instead
of publishing again.

## Things to know

- The edit applies to the newest published revision, even when readers are pinned to an older one.
- A replacement that would swallow or lose a neighbouring section, for example an unclosed code block or
  a heading of the same level inside it, is refused with `section_boundary_broken`.
- Section ids belong to this instance and are not part of an artifact export. When a page is replaced as
  a whole, ids carry over to the sections that are recognisably the same; an ambiguous rewrite can give
  sections new ids.
- A page over `artifacts.limits.max_sections_per_revision` sections cannot be edited by section.
