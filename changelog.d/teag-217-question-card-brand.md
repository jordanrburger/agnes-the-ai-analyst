### Fixed
- **A white-labelled instance no longer introduces itself as Agnes when it
  asks a clarifying question.** The chat's question card ("Agnes has some
  questions"), the "couldn't be reached" outage notice, the "answer was
  interrupted" notice, and the exported-transcript role label were plain JS
  literals with no per-request brand fallback of their own — the one corner
  of the chat surface `#2613`'s brand-seam sweep missed. All four now read
  the operator's configured brand through `chat.js`'s existing `_brandName()`
  seam.
