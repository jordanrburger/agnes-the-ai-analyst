### Fixed
- With "Hide weak search results" on, the combined search keeps the glossary entries that match the most query words among the entries the glossary returned for the query, instead of the first ones, so an exact match within that window no longer drops out.
- The descriptions of `knowledge.retrieval.min_lexical` now say what the value is: a match score, not a share of words. A passage that has every query word once scores 0.5, so values above 0.5 hide such passages.
