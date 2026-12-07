### Changed

- Counting the documents that mention a phrase is faster on large Collections: the word order is checked against the stored search vector, and the query uses parallel workers.
