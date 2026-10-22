### Changed
- **Every page shows a record's state the same way: a shape and a word.**
  Failed is a red octagon, something waiting on you an amber triangle,
  running a blue spinner, and ready, paused, stopped or draft a plain word
  in green or grey. The coloured pills, dots and coloured words that said
  the same states differently on different screens are gone, including on
  the pages still rendered by the server (`ds.status_mark`). Kinds and
  categories (a source's transport, a risk level, "Linked", "Per user") are
  soft tinted chips, never solid fills, and counts are plain text. Healthy
  rows in long lists stay quiet, so the marks that remain are the ones that
  need attention. A connection's sign-in keeps its amber pill.

### Internal
- `PageHeader`'s `status` takes a required `tone` (or `{ signIn }`);
  `toneForColour`, `StatusLabel` and `theme/status-ink.ts` are removed, the
  status-glyph guard also catches icon names without the `Icon` suffix, and
  `StatusMark` carries its own stylesheet so islands outside the pattern
  bundle render it.
