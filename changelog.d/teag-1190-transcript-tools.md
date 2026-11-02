### Fixed
- **Session transcripts get their debugging tools back.** On `/admin/sessions/{user}/{file}`,
  Next error jumps from one failed call to the next, `#ev-N` links open the event they name,
  a tool's input and output switch between pretty and raw and copy in one click, and each call
  shows its attributes (ids, duration, tokens, model), as the page did before it moved to React.
