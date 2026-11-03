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
