### Fixed
- **Chat transcript stops following a live turn during long agent-building
  sessions.** Content just above the reader can legitimately shrink mid-turn
  — a thinking placeholder swapped for a collapsed tool card, a withheld
  sources/next-actions trailer, the finalize collapse clamp — and the
  browser answers by clamping the scroll position down. That clamp fires the
  same `scroll` event a genuine scroll-up does, so the transcript silently
  stopped following and the "Jump to latest" button stayed hidden (the
  reader never actually left the floor). The auto-scroll detectors now tell
  a shrink-driven clamp apart from a real scroll-up by where it lands: a
  scroll-up always moves away from the floor, a clamp lands exactly on it.
