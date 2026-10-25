### Added
- **Choose fonts and width in the artifact web editor.** A **Page** button sets
  the heading font and the body font (Default, Serif or Sans) and the page
  width (Normal, Wide or Full); the choice is kept in the document's header
  (`agnes: font`, `agnes: width`), so the CLI, MCP and agents read it the same
  way. Default is Inter, so while `artifact_web_editor` is on every new Markdown
  version, from any surface, is rendered in Inter; versions published earlier
  keep their stored page. A published version carries its fonts inside the page
  (about 180 KB for Default), and the editing canvas now uses the same sizes and
  spacing as the published page.
