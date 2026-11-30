### Fixed
- **The app's "You can’t open this artifact" page now says a pasted link may
  have been cut.** Opening `/artifacts/<id>` or `/artifacts/sheet/<id>` for an
  id you cannot open, and the Request access page for a link that no longer
  works, now add that a link copied from a chat or an editor may have lost a
  trailing `_` or `-`, as the CLI and the reader page already do. The page
  still reads the same whether the artifact does not exist or you cannot open
  it.
