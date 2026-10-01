### Fixed
- **Reloading `/agents` right after clicking "New agent" no longer leaves an "Untitled" draft behind.** The page now remembers a create that was still in flight, and the next load of `/agents` discards the untouched placeholder that create left on the server. Drafts you have renamed, edited, published, or that another tab created outside that click are never touched.
