### Fixed
- **The chat agent's self-review of a `.docx` or `.xlsx` it authored no longer
  risks reading stale pages from an earlier render.** The workspace prompt now
  renders documents into their own `/tmp/doc-preview` directory and clears it
  before converting, as the slide workflow already does, and its opening line
  names the preinstalled `libreoffice-writer` and `libreoffice-calc` alongside
  `libreoffice-impress` and `poppler-utils`.
