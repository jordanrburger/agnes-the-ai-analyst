### Fixed
- **A private mark now always wins over session analysis.** A session marked
  private while it is being analysed keeps no facet row and no memory signal,
  even when the mark lands during the model call. An uploaded file of a marked
  session costs no analysis call. A mark now hides a conversation only when
  the person it belongs to made it, so marking someone else's session id
  hides nothing. Because a mark leaves an uploaded file on disk, admins can no
  longer read such a file: the transcript view and download answer
  `403 transcript_private`, the sessions search shows no snippet from it, and
  conversation topics leave it out.
