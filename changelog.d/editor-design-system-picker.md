### Added
- **Choose a design system in the browser editor's Page settings.** **Page** now has a **Design system** picker: pick one of your organization's design systems and the document takes its colours (and its fonts when they are among the bundled families, otherwise Inter), in the editor, in **Preview** and in the published page, in light and dark. The choice pins the version shown and is written as `agnes.design_system` in the document header; a design system without a dark look stays light. Behind the existing `artifact_web_editor` switch.

### Changed
- A Markdown header that names a design system (`agnes.design_system: ds_<id>@<n>`, or `null` to clear) is now honoured by the REST API, CLI and agents too, and a request that names a different design system than the header is refused with `409 design_system_conflict`. A header the server cannot read that contains the key is refused with `422 design_system_invalid` instead of being ignored. A Markdown publish no longer fails because the design system it inherited from its base version was deleted when the header names none.
- **Preview now refuses a page over the HTML size limit** with the same message publishing gives.
