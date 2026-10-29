### Fixed
- **Semantic models with the same name keep their id across syncs.** When one of two
  same-named models in a source was removed or became invalid, the other took over its
  id and read the access and data package links an admin had set on the removed one.
  A model that carries an upstream id now keeps the id it was stored under, and a
  different model written over an existing id starts without that id's grants and links.
