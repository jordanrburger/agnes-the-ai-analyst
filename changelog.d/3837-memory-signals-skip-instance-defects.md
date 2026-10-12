### Fixed
- **Corporate memory stops proposing bug reports as memory items.** Session
  analysis no longer records as a knowledge signal what a document collection,
  knowledge base or fact graph contains, lacks or gets wrong (a duplicate or
  unlinked entity, a figure no document records, two notes that disagree), how
  an app, tool or outside service behaves (bugs included), or the assistant's
  unconfirmed guess at the cause of an odd number; the signal pass drops them
  too. These had been arriving in the review queue as `source_gap` memory
  proposals. Conversations already analysed keep their signals: the signals
  prompt version stays 3, so nothing is re-analysed.
