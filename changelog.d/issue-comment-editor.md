### Added
- **The reply box on a report is now a formatting editor, not a plain
  textarea.** Bold renders bold as it is typed, a link renders as its label,
  and the markdown markers hide themselves while the caret is elsewhere —
  the text in the box is still exactly the markdown that gets sent, so
  nothing new had to learn the dialect. A toolbar offers bold, italic,
  inline code, link, bullet and numbered lists, quote and code block, with
  `Cmd/Ctrl+B`, `I` and `K`. The 8 000-character cap is now visible as a
  counter instead of being a limit you discover by hitting it.
- **Six formatting icons** (bold, italic, code, ordered list, code block,
  quote) joined the vendored Lucide sprite as UI chrome — they are not
  offered to the model.

### Internal
- **CodeMirror 6 is vendored as a prebuilt bundle**, built by
  `scripts/vendor/codemirror/build.sh` (exact version pins, one command) and
  committed like every other file in `static/vendor/`. No `package.json`, no
  install on deploy, nothing in CI, and nothing an on-prem host runs; it is
  lazy-loaded on first drawer open, so the report list costs nothing. A test
  pins its checksum always and re-runs the recipe byte-for-byte under
  `AGNES_VERIFY_VENDOR_BUNDLE=1` — every package in the install closure is
  pinned exactly, not just the six the bundle imports, because `npm install`
  resolves the rest through a range otherwise. If the asset is missing, or
  answers with nothing, or the editor cannot be built, the plain textarea and
  its hint stay exactly as they were and no toolbar appears.
