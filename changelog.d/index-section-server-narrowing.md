### Internal

- The `IndexSection` list pattern can now hold a list that is searched and filtered on the server: a search without a client-side matcher, a `filter` toolbar control, and a page-supplied count text. A server search that finds nothing keeps the toolbar and reports "nothing found" instead of the empty-list state.
