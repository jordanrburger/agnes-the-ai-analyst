---
title: Page links and backlinks
summary: See which pages of an artifact link to a page, and which pages it links to.
section: Building with {{ brand }}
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

## The map of pages

When an artifact has pages, its Pages list in the reader opens with a map of them. The home page
is the starting point, and an arrow runs from each page to every page it links to. Select a page
on the map to open it. A page that no chain of links from the home page reaches is marked "Not
linked from the home page", so readers can still find it and authors can see where a link is
missing. The map follows the same rules as backlinks: trashed and unpublished pages are left out,
and while older revisions are still being indexed no page is marked. An artifact with more than
150 pages shows the list alone, and the list under the map works as before.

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

In an HTML page, put a `<meta name="agnes-page-links">` tag with a code of 16 characters (digits and the
letters a to f) of your choosing near the top of `<head>`, and write each link in this form, with
the same code in `data-agnes-n` and in the closing comment:

```html
<meta name="agnes-page-links" content="5f1c9a7e2b3d4c60">
...
<a href="agnes-page:ap_0123456789abcdef0123456789abcdef" data-agnes-page="ap_0123456789abcdef0123456789abcdef" data-agnes-n="5f1c9a7e2b3d4c60">onboarding checklist</a><!--/agnes-page:5f1c9a7e2b3d4c60-->
```

`data-agnes-page` repeats the target. Write the opening tag exactly like this, on one line, with
the attributes in this order and single spaces between them (a `title` of up to 200 characters may
follow `data-agnes-n`);
a link written any other way stays as it is. Readers then get a link to the page as it is
now; a link to a page that was deleted or is not published shows as plain text. An HTML page
without the tag is shown exactly as you published it. Put the same `agnes-page:` links in the
page's Markdown companion: that is where backlinks are read from.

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
