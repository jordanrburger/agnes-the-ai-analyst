---
title: Find nearby artifacts
summary: See which other artifacts cover a topic similar to an artifact, one of its pages or one section, and where they match.
section: Building with {{ brand }}
order: 33
requires: better_search
---

Before you write something new, or when you want to link related work, ask
{{ brand }} what already covers the same topic. **Nearby artifacts** compares
an artifact with every other artifact you can open and lists the closest
ones, with the sections that matched.

## See nearby artifacts on the artifact page

Open the artifact's page and unfold **Nearby artifacts**, under the Knowledge
map (in the Connections view when the artifact page has views). The list
loads when you unfold it and shows the five closest artifacts. Each one shows:

- its title, which opens it in the reader: the page that matched, or the main
  document. Without a reader address it opens the artifact's page instead;
- "Covers N%": how much of your artifact it covers;
- the strongest match, your heading and theirs, and the terms both share;
- **Related** when the two are already joined by a link or a related link;
- **Why it matches**, which unfolds every matching pair of sections, your
  heading first, then theirs with the start of their text.

If you can edit the artifact, **Add to related** adds the result as a related
artifact; the Knowledge map and the list update right away. When nothing is
close enough, or the artifact is not indexed yet, the list says why. The
section is not shown where nearby artifacts are turned off.

## From the document menu

While you read a document, signed in and with access to the artifact's page,
choose **Nearby artifacts** in the document's menu (the round button with
three lines). It opens the artifact's page in the same tab with **Nearby
artifacts** already unfolded. The row is not on a page of the artifact, and
the author can hide it under *Menu shortcuts*.

## From a selected passage

While you read a document's main page, signed in and with access to the
artifact, select a passage and choose **Similar sections** next to the
selection. The button is there both on the reading page and in the artifact
viewer, next to **Comment** and **Copy link**. A small window lists up to five
other artifacts with a section close to the section your passage is in: the
artifact's title, which opens it in the same tab (in the viewer, the viewer
moves to that artifact), the matching heading and the start of its text. Each artifact
appears once, with its closest section. The window says which of your sections
was compared; when your selection runs into later sections, the comparison
starts from the one where it begins.

The button is offered only on the current version of the document; an older
version has no current index to compare with. When the passage is in more than one section, or under a heading
another section also has, select a longer or different passage. When the
document is not indexed yet, or nothing is close enough, the window says why.
Only artifacts you can open are listed. The button is not on a page of the
artifact, not shown while viewing as another person, and is hidden together
with **Nearby artifacts** when the author hides that shortcut.

## Ask for nearby artifacts

In a terminal:

```
agnes artifact nearby ARTIFACT_ID
```

An agent asks the same with the `artifact_nearby` tool, for example when you
say "is there already a write-up on this?". You can narrow the comparison:

- `--page PAGE_ID` compares one page of the artifact.
- `--heading "Plan > Risks"` compares one section, found by its heading and
  the headings above it. Its own heading alone (`--heading Risks`) is enough
  when no other section has that heading; otherwise you get the full paths to
  choose from. Add `--page` for a section of a page; without it, the
  section is in the main document. `--heading ""` is the text before the first
  heading.
- `--limit 5` shows at most five results (up to 25).
- `--json` prints the full answer for a script.

## Beside an artifact in the chat

When an artifact is docked beside a conversation (**Ask {{ brand }}**,
**Discuss in {{ brand }}** or **Show beside chat**), the panel has two tabs:
**Document** and **Nearby artifacts**. Open **Nearby artifacts** to compare the
docked artifact with every other artifact you can open; nothing is compared
until you open the tab. The panel always compares the whole artifact, its main
document and its pages together, because it shows only the main document. You
see at most five results. Each shows:

- the title, which opens the other artifact on its reader in a new tab, on
  the matched page when the match is on a page;
- how much of your artifact it covers;
- the strongest match, your heading first and then theirs, and the words both
  texts share;
- **Related** when the two are already joined by a link or a related link;
- **Why it matches**, which lists the matched sections with the start of their
  text.

There is no "similar to this section" action on a heading of the document
itself: the document runs in a sealed frame that {{ brand }} does not add
controls to. To compare one section, use `agnes artifact nearby` with
`--heading` (below) or ask an agent.

The tab is there only where Nearby artifacts is turned on.

## Reading the results

Each result shows a score from 0 to 1: how much of your artifact the other
one covers, weighted by how long each section is. It is not a check for
duplicates, and it is one-way: artifact A can cover most of B while B covers
only a little of A. Under each result are up to three pairs of matching
sections, your heading first and then theirs, with the start of
their text. A sentence under each result says why it is close: how much it
covers, the strongest matching pair of headings, and words both texts use, such
as "Covers 62% of this document; strongest match: "Root cause" and "Downstream
write pressure"; shared terms: warehouse, backfill." "(linked)" means the two are already joined by a link or a related
link.

Only artifacts you can open are compared, and your artifact itself never
appears. An agent gets, with each pair, the call that opens that exact place.

Text that many documents share, such as a "Definition of done" in every
component page or the same sections in every postmortem, does not make two
documents look close: {{ brand }} recognises such template text by itself
and leaves it out of the comparison. Results
with a low score are not shown; an admin sets how low under Artifact search
in the server settings. When nothing is close enough, the answer says so.
For a long document, the comparison uses its 32 longest sections, taken from
the main document and its pages in turn.

## When there are no results

The answer then says why in one sentence:

- No embedding model is connected on this instance. Ask an admin.
- The artifact is not indexed yet, for example right after you published a new
  version. Try again in a few minutes.
- The artifact has no text to compare, or the page has no Markdown text.
- The comparison ran out of time. Try again, or narrow it to one page or one
  section.

Pages are compared only where artifact pages are turned on.
