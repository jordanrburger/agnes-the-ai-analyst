### Added
- Artifact settings: **Opens in** (`open_as`) lets an author choose how members open an artifact, in the normal Agnes viewer (the default) or as a full page, the standalone viewer that fills the window. It is meant for HTML app prototypes and mockups. Set it from the artifact's settings, `agnes artifact settings <id> --open-as viewer|full-page`, the `artifact_settings` tool's `open_as`, or `PATCH /api/artifacts/{id}` with `{"open_as": "full_page"}`; it travels with export and import.

### Fixed
- Artifact viewer: an expand button in the bar opens the page or version on screen full screen in a new tab (**Open in new tab**, now also keeping the page and version), and **Open map** under Contents shows the space map inside the app instead of sending people to a separate page.
- Artifact viewer: an artifact open in Agnes keeps its document, and anything typed into it, while Agnes restarts; a note says Agnes is restarting and the page reconnects by itself instead of replacing the document with an error.
- Artifact viewer: **Contents** no longer grows to fit long titles; it and the side panel can be resized by dragging their edge or with the arrow keys, and the width is remembered.
