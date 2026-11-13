### Fixed
- **An empty model reply no longer wipes a long document's facts.** With the
  `extraction_facts_empty_reply_guard` switch on (off by default), a reply
  with no facts on a document of at least `extraction.facts.empty_reply_min_chars`
  characters (default 20000) is not cached and not shipped, so the document
  keeps its facts, and it is read once more in sections cut at paragraph and
  line boundaries. Still empty, its ledger status is `empty_reply` and it is
  read again once its content, the model or the prompt changes. The run report adds `empty_replies`,
  `empty_replies_rescued` and `empty_replies_still_empty`. Both transports.
