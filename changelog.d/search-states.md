### Changed
- **Document search answers in chat are one honest block.** After a document search, the answer shows a single block
  that says where Agnes looked and either lists the files (link to the source, folder, matching passage) or explains
  what happened: the search failed (with "Search again" when a retry can help), stopped early, a collection is still
  being indexed for the first time, nothing matched, or no collections are shared yet. The no-match text is the same
  whether or not a file the person can't open exists. Failed document searches no longer print the raw error under the
  steps when the block explains them.
- **Choose files in a document answer.** "Choose files" lets people tick files, then copy just those links (pasted as
  clickable names, with a plain-text fallback) or "Ask about these", which puts the chosen files in the message box as
  the subject of the next question.

### Added
- `GET /api/collections/search` and the `collections_search` tool return each hit's `path` and a `searched_in` summary
  (`count`, up to five collection `names`, `path_prefix`). An empty result also carries `still_indexing`, the number of
  searched collections with nothing indexed yet. `path` is fenced as untrusted content in tool output, like `filename`.
