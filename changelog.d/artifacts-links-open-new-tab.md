### Fixed

- Artifacts: a link that opens a new tab from an artifact (`target="_blank"` or `window.open`) now opens an ordinary tab. Agnes loads normally in it and a link back to the reader host opens; before, the tab inherited the artifact's sandbox and Agnes showed "Couldn't load your conversations". The artifact itself stays sandboxed.
- Artifacts: links inside a document on the review page and the visual diff open in a new tab instead of failing with "refused to connect"; in-page `#section` links still scroll in place. This covers links inside a highlighted comment passage and links in inline SVG diagrams.
