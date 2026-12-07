### Changed

- Collections search re-ranks its best passages with the search re-ranker by default (switch `collections_rerank`) when `search.reranker` is set. The text of those passages goes to that re-ranker; a question with a digit, fewer than five words or mostly capitalised words is never sent. An instance that set the switch to `false` keeps it off, and an instance with no re-ranker is unchanged.
