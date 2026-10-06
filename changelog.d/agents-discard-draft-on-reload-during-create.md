### Fixed
- **Reloading `/agents` right after clicking "New agent" no longer leaves an "Untitled" draft behind.** The page now remembers a create that was still in flight, and the next load of `/agents` discards the untouched placeholder that create left on the server. Drafts you have renamed, edited or published, and drafts another tab created, are never touched.
