---
title: Sheets
summary: Keep a spreadsheet with formulas as an artifact, edit it together in the browser, and publish it as a read-only table people can download.
section: Building with {{ brand }}
order: 31
requires: artifact_sheets
---

## What a Sheet is

A **Sheet** is an artifact that holds a spreadsheet instead of a document: a
budget, a model, a price list, anything with rows, columns and formulas that
people keep working on. Like every artifact it has a stable link, numbered
versions and the same sharing as any other artifact (see
[Artifacts](/documentation/artifacts#sharing)).

A Sheet holds one **workbook**: one or more **sheet tabs**, each a grid of
cells. An artifact is a Sheet or a document from the moment it is created; it
never turns into the other.

## Creating a Sheet

Open [Artifacts](/artifacts), choose **New**, then **New sheet**. Give it a
title and either leave it empty or start from an `.xlsx` file, then
choose **Create sheet**. A new Sheet is private: only you can open it until you
share it.

When you start from a file, {{ brand }} keeps its sheet tabs, cells, values
and formulas. It cannot keep these, and tells you which of them your file
had:

- data validation rules
- charts and drawings
- cell comments
- pivot tables
- formatted tables (they become plain cells)
- links to other workbooks
- macros

It also lists cells whose formula ends in an error, so you can check them.

## Editing

Open the Sheet and choose **Edit sheet**. You edit it like any spreadsheet:
type a value, or a formula starting with `=` such as `=SUM(B2:B6)`; add,
rename and switch between sheet tabs. Numbers and dates use English formats (a
dot for decimals, for example `1234.5`).

Your changes are saved as you type; the editor shows **Saving…** and then
**Saved**. To replace the whole workbook with a file,
choose **Import xlsx**. **More** → **Download draft as xlsx** gives you a copy
of what is in the editor right now.

## One shared draft

Everyone who can edit the Sheet works on the same **Sheet draft**. A change
one of you saves appears for the others within a few seconds, and the editor
lists who can edit. Readers never see the draft, only published versions.

If the Sheet changes elsewhere at the same moment you make a change, your
change is not saved: the editor reloads the Sheet and says
"The sheet changed elsewhere; your last edit was not saved." Make the change
again on what is there now.

Anyone who can edit may publish the draft, so everything saved in it can
become visible to readers. Do not keep something in a shared Sheet that one
of its editors should not publish.

## Publishing

Choose **Publish** to make the current draft a new version. If someone
published a newer version since your draft was based on one, {{ brand }}
asks you to base the draft on the newest version first, keeping your cells.

Readers of the Sheet see:

- a read-only table of every sheet tab, with the values computed when the
  version was published;
- **Download xlsx** in the reader menu, which downloads that version as an
  `.xlsx` file with its formulas.

Hidden sheet tabs, rows and columns are shown on the reader page, and they
and the formulas are in the downloaded file. Hide nothing there that readers
should not see.

To go back to an earlier version, choose **More** → **Reset to a version**.
This replaces the draft and drops every editor's unpublished changes. Only a
person can do this, never an assistant.

## Asking an assistant to fill a Sheet

You can ask {{ brand }} in a chat to create a Sheet, fill it with data and
formulas, read it back and publish it. An assistant writes into a Sheet only
when it created that Sheet, or when the owner let it edit the Sheet's content
(see [Let an agent edit content](/documentation/artifacts#let-an-agent-edit-content)).
It keeps formulas as formulas, and it publishes only when you ask it to.

## From the command line

`agnes artifact sheet` works on a Sheet's draft:

```bash
agnes artifact sheet create "Q3 budget" --file budget.xlsx
agnes artifact sheet read <artifact> --range A1:D20
agnes artifact sheet write <artifact> --cell B7==SUM(B2:B6)
agnes artifact sheet publish <artifact>
```

`show`, `changes`, `import`, `export`, `reset` and `rebase` cover the rest;
`agnes artifact sheet --help` lists them.

## Limits

Your administrator sets the limits. By default a Sheet holds at most 100,000
filled cells and 50 sheet tabs, an imported file is at most 10 MB, and a
workbook at most 8 MB. A change whose recalculation takes more than a few
seconds, or too much memory, is refused and not saved.

## Not available yet

- Charts, cell comments and live data from your data sources.
- Other spreadsheet locales than English.
- A very expensive formula can make the browser tab freeze before
  {{ brand }} refuses it. Close the tab and open the Sheet again; the change
  was not saved.
