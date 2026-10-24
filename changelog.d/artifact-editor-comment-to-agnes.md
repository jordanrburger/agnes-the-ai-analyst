### Added
- **Ask Agnes to fix an open comment in the browser editor.** With the editor assistant on
  (`artifact_editor_assistant`), the Comments tab shows **Ask Agnes to fix this** under an open
  comment. Agnes proposes a revision of the commented passage, shows the exact comment text it
  was given, and you Accept or Reject as with any proposal. The comment is never resolved for you.

### Fixed
- **A request to the editor assistant that loses access during the call is now audited** with its
  turn id and charge instead of dropping them.
- **An unknown model name is reserved at the dearest known price** in the editor assistant's daily
  spend limit, instead of at a cheaper default.
