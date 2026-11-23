### Changed
- **Nearby artifacts explain results without title echoes and boilerplate.** The
  strongest match no longer repeats a document's title when its top heading is
  the title (it is left out when no other heading remains), shared terms skip
  words that appear across a large share of the instance's documents, and HTML
  leftovers such as tag names and `key=value` attributes are no longer counted
  as terms.
