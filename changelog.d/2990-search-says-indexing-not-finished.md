### Fixed

- Collection search says when indexing is not finished: the response carries an `indexing` note while files are still being read or passages are still being embedded, so an empty result for a query in another language than the documents is no longer read as "the documents do not contain it". `agnes collections search` prints the note.
