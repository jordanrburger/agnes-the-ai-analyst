### Added
- **A native Artifacts page in the macOS app.** The Artifacts row now opens
  a page with the web's views (All I can see, My work, Sent to me, Watching)
  and their counts, a search, a Draft/Final filter, a sort and cards with
  title, summary, owner, sharing, status, last update, open comments and
  tags, paged with Load more. A card opens the artifact's details: its
  versions, its comments with replies (comment and reply from the app),
  Watch, a "Read as text" view of the document, and Open, which takes you to
  the artifact's own page in your browser. The app never shows the author's
  page itself and opens links only on the instance's own hosts. With an older
  Agnes CLI the row keeps opening the web page.
- **`agnes artifact list --envelope --json`** prints
  `{data, total, limit, offset, view, source}` so a client can page by
  offset; plain `--json` still prints the bare array. **`--exclude-trashed`**
  leaves artifacts in the trash out, as the web list does.
