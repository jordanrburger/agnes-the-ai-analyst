### Fixed
- **Editing an artifact no longer queues a search sweep that spends a minute finding nothing.** After each artifact edit the index sweep ran the whole-corpus template detection again, about 70 seconds on a corpus of 785 artifacts, and it changed no flag. The detection now runs only when the stored section vectors changed since its last finished run in that process.
