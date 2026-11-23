### Internal
- A document that comes from any source, as text or as a file, now enters indexing through source-neutral functions in `src/ingest/document.py` that extract its text and embed its chunks in slices. The collection ingest runner calls them in the same order as before, so the chunks and vectors it stores do not change.
