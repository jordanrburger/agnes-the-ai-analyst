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

## Writing a link to another page

A link to another page of the same artifact names the page, not its reader link, so it keeps
working when the share link changes. Write `agnes-page:` followed by the page id
(`ap_` and 32 digits and letters a to f, shown by `agnes artifact page list <artifact>`), or
`agnes-page:home` for the homepage.

In a Markdown page, use it as the link target:

```markdown
See the [onboarding checklist](agnes-page:ap_0123456789abcdef0123456789abcdef) or go back
to the [overview](agnes-page:home).
```

In an HTML page, links to other pages work once your administrator has turned on links in HTML
pages. Put a `<meta name="agnes-page-links">` tag with a code of 16 characters (digits and the
letters a to f) of your choosing near the top of `<head>`, and write each link in this form, with
the same code in `data-agnes-n` and in the closing comment:

```html
<meta name="agnes-page-links" content="5f1c9a7e2b3d4c60">
...
<a href="agnes-page:ap_0123456789abcdef0123456789abcdef" data-agnes-page="ap_0123456789abcdef0123456789abcdef" data-agnes-n="5f1c9a7e2b3d4c60">onboarding checklist</a><!--/agnes-page:5f1c9a7e2b3d4c60-->
```

`data-agnes-page` repeats the target. Write the opening tag exactly like this, on one line, with
the attributes in this order and single spaces between them (a `title` may follow `data-agnes-n`);
a link written any other way stays as it is. Readers then get a link to the page as it is
now; a link to a page that was deleted or is not published shows as plain text. An HTML page
without the tag is shown exactly as you published it. Put the same `agnes-page:` links in the
page's Markdown companion: that is where backlinks are read from.

## Publishing many linked pages

A page gets its id when it is created, so pages that link to each other are usually published
twice: once to create each page, then again with the links filled in. Every page version counts
toward the daily version limit, which applies per artifact and per person and resets at midnight
UTC (200 versions by default). An artifact of 90 interlinked pages needs about 180 versions on
the first day. If you reach the limit, publishing answers that the daily version limit was
reached; try again the next day, or ask an administrator to raise **Versions per artifact per
day** (`artifacts.limits.max_versions_per_day`) in [Instance settings](/admin/server-config).
The change applies at once, without a restart.
