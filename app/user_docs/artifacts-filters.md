---
title: Artifacts with search and filters
summary: Try the Artifacts list with view tabs, Library-style filters, saved views and display choices, and tell us what you think.
section: Building with Agnes
order: 32
requires: artifacts_filters_preview
---

## What it is

[Artifacts with search and filters](/artifacts-filters) is one of two new
designs for the Artifacts list that {{ brand }} is comparing. The other is
[the new Artifacts page](/artifacts-preview), which keeps topics, people and
agents in a panel beside the list. Both show the same artifacts as the
[current Artifacts page](/artifacts); nothing about your artifacts changes,
and the current page keeps working exactly as before.

## Views

Tabs above the list are views of your artifacts: **All I can see**, **My work**
(what you own), **Sent to me** (what was sent to you or one of your groups),
**Watching**, and for admins **All on instance**. Each starts from its own,
empty set of filters. **Sent to me** leaves out what everyone on {{ brand }}
can open; those are in **All I can see**.

At the end of the tabs, **Design systems** lists the design systems your
artifacts can use, with a link to each one's style guide; **New design system**
creates one there, and admins can add the starter set that ships with
{{ brand }}. **Content systems** lists the document types (the outline a
document follows) and writing styles (how its sentences read) you can use,
built in and from the Store, each with a link to its guide.
**Trash** holds what you moved to the trash.

### Saving a view

The filters you apply sit together in one bar under the search box. When you
want to come back to them, select **Save as view** at the end of that bar (or
**+** after the tabs). The bar becomes the new view: a name and an optional
description, then **Create view**. Under the description a note says which tab
the view starts from and any sort, grouping or hidden fields it will keep.
Below that sit the view's filters as chips: select a chip to change it, its
**×** to remove it, and **+** (**Add filter** while there are none) to add
another. The icon at the end of that row is **Display**, for the view's
order, grouping and fields.
While you create or edit a view, the search box and toolbar step aside. A view
keeps the tab it starts from, its filters, its sort and its display choices.
It does not keep a search; if one is active, the note says so. Each view needs its own name. The view becomes a tab of its
own, named on the page with its description; when there are more views than
fit, the rest wait under **more** after the tabs. Design systems, Content
systems and Trash cannot be saved as views.

Change a saved view's filters, sort or display and **Reset**, **Save as new
view** and **Save view** appear in the filter bar: put it back as it was, keep
the changes as a second view, or update this one. If you move to another tab
first, the changes wait for you, and a dot on the view's tab marks it as
changed until you save or reset it. Point at the open view's tab
and a small pencil appears: it opens the same bar to rename the view, change
its description or filters and **Save view**, or **Delete view**; **Undo** in
the message brings a deleted view back. When tabs do not fit,
the rest wait in the **more** menu after them, built-in tabs included; when
the open view is in there, the menu is highlighted and offers to edit it.
On a phone, one menu holds every view, Design systems and Trash.
Display choices on the built-in tabs belong to each tab, so grouping My work
does not regroup All I can see. A link to a saved view opened in a browser
that does not have it shows its filters and says so. Saved views
are yours alone and, for now, stay in the browser you made them in.

## Search, filters and sort

Type in the search box to search titles, summaries, owners and the text of the
documents; the list updates as you type. When a search matches inside a
document, the matching passage is shown under the title.

**Filter** (or press F) works like the filter on the [Library](/library). It
lists the things you can filter by: **Tags** (your own), **Status** (draft
or final), **Data** (live or static), **Owner**, **Agent**, **Topic** (the
topics {{ brand }} picks out of each artifact, shared by everyone, unlike your
tags), **Access** (private, selected
people, everyone or a public link), **Edited** (today, the last 7 days, the
last 30 days, or older than 30 days) and **Comments** (has open comments or
not). Pick one to see its values and how many artifacts each would show with
your other filters. Status, Data, Access, Edited and Comments always list all
their values, so the menu reads the same every time: a value with nothing in
it right now shows 0, muted, and you can still pick it, for example for a
saved view that should catch artifacts with open comments when they come.
Tags, Owner, Agent and Topic list only the values your artifacts carry.
**Edited** takes one range at a time, since a shorter range sits inside the
longer ones; select the chosen one again to clear it. Elsewhere, tick as many
as you like. Several values of one filter show artifacts
that match any of them; several filters show only artifacts that match all of
them. **Tags** and **Topic** can also ask for all of the ticked values: a
switch at the top of their list chooses between **Any** and **All**. Tags start
on **All**, topics on **Any**, and the chip says which, such as "Tags, all of:
board, q3". **Clear all** removes every filter at once, and **Undo** in the
message that follows brings them back. Each filter you use appears as a chip under
the search box, such as "Owner: You, Priya Raman" or "Tags, all of: board,
q3". Select a chip to change its values, its × to remove it, or **Clear
all**.

The list loads 200 artifacts at a time, in the current order, and loads the
next ones as you scroll to the end (or select **Load more**). The line under the
list says how many of how many are loaded. A search, a single topic and a tag
look through everything; the other filters look at the loaded artifacts, and a
count with a + means more may match further down.

**Display** first chooses the **Layout**: **Grid**, the default, where each
artifact is a card that opens with a small preview of how it looks now, or
**List** (a table). The layout you pick applies on every tab and is remembered
in this browser. A preview loads once its card comes on screen and is let go
when it scrolls away, so a long grid stays quick. It is read
only: live data and the reader menu load only when you open the artifact
itself. Select a card to see its details, as with a row. Each card has a checkbox
in the corner of its preview, shown on hover and on every card once you have
ticked one, for the same actions on several artifacts as in the list. When an artifact has an uploaded or extracted
[cover image](/documentation/artifacts), the card shows it instead of the live preview. A card shows a plain
placeholder when there is nothing to preview, for example in the trash.

Display then sets the order under **Ordering**: last edited, created, title or
most opened, and best match while you search. When the order is not the default, Display
carries a dot and the bar above the list says so (for example "Sorted by
title"). Display also groups the list by status,
owner, agent, tag, access or when it was last edited, each group with a count
that you can fold away, and chooses what each artifact shows: its status,
tags, summary, marks (new, live data, open comments, link warnings), who made
it, who can open it, how often it was opened (on artifacts you manage with
readership on; off by default), and when it was created or last edited. An artifact with
several tags appears under each of them, and tags are ordered as in your
**Tags** list, most used first. {{ brand }} remembers your display
choices in this browser, and **Reset to default** brings back the usual view.
**New artifact** opens a dialog to upload an HTML or Markdown file or paste
Markdown, with who can open the link, a document type, a writing style and a
design system. Publishing opens the new artifact. On the Design systems tab,
**New design system** creates a design system instead.

The ⓘ beside the page title opens **What can artifacts do?**: six situations,
each with a prompt to copy and hand your assistant. When All I can see or My
work is empty, the same situations show in full, with **New artifact**.
**My watches** on every view opens your [watches page](/me/artifact-watches), where
you choose where notifications go.

If nothing matches, the page says which filter to remove to get results back.

The address of the page holds the whole view, so you can bookmark a filtered
view or send its link to a colleague, and it survives a refresh.

## What a row tells you

Each row starts with a coloured dot for its status: green for final, grey for
a draft. Then come the title, your tags and a one-line summary, who made it
(an agent shows with its own mark, and whose agent it is), who can open it,
and how long ago it was last edited; hover a date to see the exact time. Small
marks appear only when they apply: **New** (shared with you and not opened
yet), live data, the number of open comments, and for your own artifacts a
password or a public link that expires soon.

The eye at the end of a row watches the artifact, your own included: you hear
about new versions and comments on your default notification channel, which
you choose on your [watches page](/me/artifact-watches). The first time you
watch something without a channel, a dialog asks where changes should go: one
of your channels, or a new one (your agent, or a URL of yours). That choice
becomes your default, so the next watch is one click. On everything you
watch the eye sits on a filled background; select it again to stop.

## Details beside the list

Select a row to see its details beside the list without leaving it. At the
top sit **Share** (if you can share it), then icons that open the artifact in
a new tab, watch it, and under **⋯** copy its link or move it to the trash.
The expand icon opens its full details page, which is also where its settings
are if you can change them. Below come the title and the summary. To rename
it, select the pencil that appears beside the title (always shown on a touch
screen) or double-click the title.

Then one line per property: **Status** (select it to switch between draft and
final), **Access** (who can open it), **Owner**, the agent that made it if an
agent did, **Tags**, **Data** (static or live, and for live data whether each
reader sees their own) and **Edited**, with the current version. Remove a tag
with its ×, and **Undo** brings it back; **Add tag** opens a list of the tags
you use, most used first, with a check beside the ones on this artifact.
Select a tag to put it on or take it off. Typing narrows the list to tags not
on it yet, so Enter adds the first match, and **Create tag** at the end of the
list makes a new one. Only you see your tags.

**Share**, or selecting **Access**, opens a dialog where the owner, or an
admin, decides who can open the artifact. **Who can open it** chooses between
only the people and groups listed, everyone signed in to {{ brand }}, or anyone
with the link; making it public asks you first, and a public link can ask for
a password. Under **People and groups**, add a person or one of your groups
and give each one a role: **Reader** opens it, **Commenter** also comments,
**Editor** also changes it and its settings. While everyone who can open it may
comment, a Reader can comment too, and the dialog says so. Each change says
what it did, in the dialog and in a message, and both offer **Undo**. A group
an admin added that you are not in shows as such; you can remove it, after
confirming, but not change it. **Who can comment** (everyone who can open it,
or only Commenters and Editors) is in the same dialog. Setting it to only Commenters and Editors is how you stop
comments on a final artifact. If
you cannot share it, **Access** says how you got access and who can change it.

**Activity** shows the latest open comments, with the passage each one is
about, a link to reply and a link to review mode for the rest, then the latest
versions. Counting readers, letting readers ask {{ brand }} about it, whether
everyone sees all comments (and, if you can edit but not share, who can
comment), presentation, reminders, webhooks and the details of live data are
on the full settings page; its **Artifacts** link brings you back to the same
list with the details still open.

Press Escape or the close button to hide the details. On a narrow screen the
details slide in over the list.

The **⋯** menu on a row offers the same actions as the details, plus **Edit tags…**, which
opens the details with the tag list ready, and **Share…**, which opens the
**Share** dialog with the people search ready. **Add tag…** on the bar for ticked rows uses the same
tag list. While you filter by tags, those tags are shown first on every row.

## Working on several at once

Tick the boxes at the start of the rows, or the box in the header to tick
every row shown. A bar above the list then marks them final or reopens them as
drafts, adds a tag, watches them or moves them to the trash; in **Trash** it
restores them. Actions that need edit rights appear only when you can edit at
least one of the ticked artifacts, and an action that cannot apply to any of
them is greyed out. Artifacts you are not allowed to change are skipped, and
the message afterwards says how many.

## Keyboard

Press / to jump to the search box and F to open Filter. Inside Filter, the
arrow keys move between the filters, the right arrow opens one, the up and
down arrows move between its values, Space ticks a value, the left arrow goes
back, and Escape closes the menu. Pointing at a filter with the mouse opens it
too. Tab moves through the rows, and Enter shows the details of the row you
are on.

## Giving feedback

Use **Feedback** at the top of the page to give a thumbs up or down and, if
you like, a short comment. Your vote is kept separately from the other new
design, so you can rate both. To go back, use **Back to the current page**;
your search and filters come along.
