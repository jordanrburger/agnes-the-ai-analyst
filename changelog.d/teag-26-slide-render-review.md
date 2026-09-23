### Added
- **Chat sandbox agents can now review a deck before delivering it.** The
  sandbox image bakes in `libreoffice-impress` and `poppler-utils` (contract
  `6`) so an agent can convert a `.pptx` it authored with `python-pptx` to PNG
  (`soffice --headless --convert-to pdf` then `pdftoppm -png`) and look at it
  before handing it over, the same self-review habit charts and documents
  already had. Taught in the workspace `CLAUDE.md`'s new **Slides** section.
