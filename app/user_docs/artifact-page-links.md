---
title: Page links and backlinks
summary: See which pages of an artifact link to a page, and which pages it links to.
section: Building with Agnes
order: 31
requires: artifact_knowledge_spaces
---

## What it shows

To see which pages of an artifact link to a page, and which pages it links to, run
`agnes artifact page links <artifact> <page>` or ask your assistant. The answer follows what
readers see now: a trashed or unpublished page is left out, and a link to a page published
later appears without any rebuild. Only pages of the same artifact are listed.

After an upgrade the answer can say it is not complete yet while {{ brand }} indexes older
revisions. A page with more links than the instance tracks is marked as cut, and running the
command again does not change that.

## Publish pages that link to each other

Pages link to each other by id (`agnes-page:<id>`). To publish a set of pages that link to each
other without publishing each page twice, reserve their ids first:

1. Run `agnes artifact page reserve-ids <artifact> --count <n>` (or ask your assistant), which
   prints up to 100 ids at a time for that artifact.
2. Write the links in every page with those ids.
3. Create each page once with `agnes artifact page create <artifact> --page-id <id> ...`.

Each page then costs one version of the daily publication limit, and readers never see an empty
page waiting for its links. A reserved id works only for the artifact it was reserved for, an id
you do not use costs nothing, and creating a second page with an id already in use is refused.
