### Fixed

- The reader host's visual diff page (`/p/<share>/diff/<a>..<b>?format=visual`) scrolls both versions together again, like the compare dialog in the app, with a "Scroll both versions together" switch, and highlights the blocks of text that changed between the two versions.
- Side-by-side comparison of two versions keeps scrolling together when the versions are too large (over 5 MiB) to highlight their changes, both in the compare dialog and on the visual diff page.
