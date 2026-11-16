---
title: Change text without touching the design
summary: Correct words, numbers or names on an HTML artifact while its layout, styles and scripts stay exactly as they were.
section: Building with Agnes
order: 32
requires: artifact_content_and_design_separation
---

## What a text edit does

An HTML artifact mixes what it says with how it looks. When an agent rewrites the whole page to fix one
number, the design often changes too. A text edit changes only the text you name: {{ brand }} finds it on
the home page, replaces it and publishes a new version in which every other character stays exactly as it
was, including the markup, the styles and the scripts.

An editor of the artifact, or an agent the owner allowed to edit its content, can run a text edit:

```
agnes artifact text-edit <artifact> --base-version N --old "Q3 revenue" --new "Q4 revenue"
```

Repeat `--old` and `--new` to change several places at once, or put the pairs in a JSON file and pass
`--replacements-file`. Your assistant does the same with its text edit tool.

## How the text is found

- Write the text exactly as the page shows it, with the same capital letters, spaces and punctuation.
- It must appear exactly once. When it appears more often you are shown the places, so you can add some
  of the words around it.
- It must sit inside one element. Text split by formatting, such as a word in bold in the middle, has to be
  changed piece by piece.
- Text inside scripts, styles, comments, the page title, form fields, charts drawn as SVG and attributes
  such as alt text cannot be changed this way.

## The Markdown companion

Some HTML artifacts carry a Markdown version of their text that agents read. A text edit changes it the
same way. When the text cannot be found there exactly once, outside code and links, nothing is published,
so the two never disagree.

## Things to know

- The edit applies to the newest version. When readers are pinned to an older version, they keep seeing
  it until you show the new one, and the answer tells you so.
- Only the text changes, but the page can still look different: longer words can wrap or overflow, and a
  script that reads the text can behave differently. Open the new version and look at it.
- The new version gets its own security review, like any other version.
- To bring back an older design, first publish that older version again as a new version, then change its
  text.
- If the answer was lost, repeat the command with the same idempotency key. You get the first result
  instead of a second version.
