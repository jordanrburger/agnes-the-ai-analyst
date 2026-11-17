### Fixed
- **A document whose design system is missing on this instance stays
  readable.** After a ZIP transfer from another instance, or once a design
  system is deleted, its stylesheet no longer returned 404 and left the page
  unstyled with text running through the outline: Agnes now serves a default
  look in its place, and the status bar says the design system is missing and
  links the Markdown version. Editors are told to import or create the design
  system and publish again.
