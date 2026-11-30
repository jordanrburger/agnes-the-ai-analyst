### Fixed
- **Passage comments on an Artifact can now point at text a page's script
  shows from an HTML attribute**, such as a slide note's heading kept in a
  `data-` attribute, alone or together with the text around it. Before, the
  comment was refused with advice to publish first, even on a live version.
  Passage comments on script-rendered text also no longer show "The text
  changed since this comment" right after they are posted. When a quote
  really is not in the published version, the message now says to select a
  shorter passage instead of only telling the reader to publish.
