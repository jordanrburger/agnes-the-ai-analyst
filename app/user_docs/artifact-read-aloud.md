---
title: Listening to an artifact
summary: Have an artifact read aloud in its own language, or another one, with a natural voice that runs on your Agnes.
section: Building with Agnes
order: 37
requires: artifact_read_aloud
---

Open an artifact and choose **Read aloud**, the speaker icon in the bar above
the document. Agnes reads it from the beginning and goes on through the whole
document. On a phone, **Read aloud** is in the menu next to the artifact's
title.

To start somewhere else, select a word or a few words in the document and
choose **Read from here** in the menu that appears next to the selection.
Agnes starts reading at the sentence you selected, whether it was already
reading or not.

Agnes prepares the audio of each version when it is published, so a document
usually starts playing at once. When it is not ready yet, for example right
after an edit, the button is dimmed while the audio is prepared and playback
starts by itself as soon as the first part is ready. A long document is read while the
rest is still being prepared.

While it reads, the same place shows:

- **Pause reading** and **Resume reading**.
- **Back a paragraph** and **Forward a paragraph**. Back goes to the start of
  the paragraph being read, and to the paragraph before it when the current
  one has only just started. A table row counts as a paragraph.
- **Reading settings**, the sliders icon; its tooltip names the reading language:
  - **Language**: Agnes picks the language the document is written in and
    marks it **Detected from the text**; choose another one to hear the
    document in that voice.
  - **Voice**: the voices offered for the language. Agnes remembers your
    choice for each language in this browser.
  - **Speed**: from 0.75× to 2×, remembered in this browser.
- **Stop reading**, which goes back to the start.

Agnes reads the version you are looking at, the way the page shows it: its
headings, paragraphs, lists and the description of each picture. A table is
read row by row, each value with its column name, for example "Region:
Germany. Revenue: 6.8 million". Brackets, symbols, dates and common
abbreviations are spoken as words, so "+21 %" becomes "plus 21 percent",
"(1 200)" in a statement becomes "minus 1200" and "e.g." becomes "for
example". It skips menus, code blocks and anything hidden on the page,
including a closed section and whatever a tab or a language switch hides when
the page opens: Agnes reads the page as it first appears on a desktop screen.
Text the page's own scripts write is read too; live data is not. A very long
document (about 120,000 characters, some 60 pages) is read up to that point,
and Agnes says so when it stops there.

To see the page as a reader does, Agnes opens it once in the isolated browser
it also uses for render checks. On an Agnes without that browser (it needs the
apps runner), or when the browser stays busy or cannot open the page, Agnes
reads the page's HTML instead: text hidden by the page's scripts or by more
complex styles may then be read as well.

The voice runs on your Agnes, so the document's text is not sent to any
outside service. An administrator can turn the feature off with the switch
`artifact_read_aloud`.

## Voices

| Language | Voices |
|---|---|
| Czech | Vypravěč |
| Slovak | Rozprávač (the Czech voice reading Slovak) |
| Polish | Lektor |
| English | Savannah, Wyatt, Imogen, Rupert |
| German | Liesel, Wolfgang |

The voice model is [ZONOS3-Mini](https://huggingface.co/Zyphra/ZONOS3-Mini)
by Zyphra (Apache License 2.0). The English and German voices are the model's
own. The Czech, Slovak and Polish voices are modelled on public-domain
audiobook recordings from [LibriVox](https://librivox.org/): *Krysař* by
Viktor Dyk and *Na srebrnym globie* by Jerzy Żuławski.
