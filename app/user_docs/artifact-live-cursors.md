---
title: Seeing who else is reading an artifact
summary: See the cursors and names of colleagues reading the same document, choose whether yours is shown, and turn it off for an artifact.
section: Building with {{ brand }}
order: 36
requires: artifact_live_cursors
---

When you read an artifact while signed in, you can see where other signed-in
colleagues are pointing on the same page: a small cursor with their name in
their own colour. The reader menu shows who is reading now, as coloured
initials ("3 people reading now").

Only people reading the **same version** of the same page see each other. Your
cursor never shows while you use touch, when you leave the page, or when the
tab is in the background. Nothing about where you point is stored.

## Choosing whether you are shown

Until you choose, you can see others but nobody sees you. The first time, the
reader menu asks:

> Show your cursor and name to others reading the same page? This applies to
> every artifact you open.

- **Show my cursor**: opens a short {{ brand }} page in a new tab that asks the same
  question; choose **Show my cursor** there and your cursor and name appear to
  others reading the same page, on every artifact you open. Then close that
  tab. The extra step is on purpose: only a page {{ brand }} itself shows, never the
  document you are reading, can make you visible.
- **Hide my cursor**: you keep seeing others, and nobody sees you.

You can change it any time with **Show my cursor** or **Hide my cursor**, in
the reader menu or, in the artifact viewer, in the menu next to the artifact's
title. The choice is yours alone and applies to every artifact.

## Who never takes part

- Visitors on a public link who are not signed in see no cursors and are never
  shown.
- The review page, the editor and an artifact embedded in another page show no
  cursors.
- An artifact with the reader menu turned off shows no cursors, because the
  menu is where you see who is reading and choose whether you are shown.

## Turning it off for an artifact

The owner or an Editor can turn live cursors off for one artifact: on the
artifact's page, open **Collaboration permissions** and untick **Live
cursors**. From the CLI: `agnes artifact settings <id>
--no-live-cursors`. Readers who have the document open stop seeing cursors
within a minute and a quarter (75 seconds).
