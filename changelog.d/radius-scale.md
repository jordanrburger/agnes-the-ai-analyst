### Changed
- **Softer corners across Agnes.** The default radius scale moves from 4 / 6 / 8 px to
  6 / 8 / 12 px, and every labelled button, plus the filter and sort controls beside
  them, now shares one 12px radius on both the React and the server-rendered pages
  (before, React buttons were 8px and the rest 9px). Instances with their own brand
  file keep the radii they set.
