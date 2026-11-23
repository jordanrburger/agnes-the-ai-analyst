### Internal
- A document that comes from any source, as text or as a file, now enters indexing through one source-neutral function, `src/ingest/document.py`, which extracts the text, chunks it and embeds the chunks. The collection ingest runner calls the same pieces in the same order, so the chunks and vectors it stores do not change.
