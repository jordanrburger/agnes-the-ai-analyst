### Fixed
- **A database backend migration no longer fails on the document reader tables.** The copy and verify steps now know the keys of those tables.
- **Library and graph reads are fast again on an instance with no reader-scoped Collection.** The per-reader access rule is applied only once a Collection is reserved for a document source, and a graph read resolves its inputs before it takes a database connection.
- **The Library Facts section no longer serves a cached summary across a change in document access.** While any Collection is reader scoped, a view-as request and a reader whose access ended get a freshly computed result.
- A permission change on `instance.yaml` that follows another one within the same instant is now picked up.
- The help of `agnes admin graph collection extract` and the admin guide name the `agnes auth login` command.
- The disabled **Sync now** button of a Confluence connection without a token shows why on hover and keyboard focus.
