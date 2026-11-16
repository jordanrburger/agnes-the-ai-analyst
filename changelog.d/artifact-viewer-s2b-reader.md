### Fixed
- **Links into the artifact viewer keep their Space trail, campaign tags and anchors.** Opening a reader link from a Space keeps the breadcrumb and the scroll position to return to, `utm_*` tags reach the visit, and a section, comment or slide anchor survives signing in.
- **Opening an artifact link follows it for your personal artifact agent again**, as it did before links opened in the viewer. Opening a version, a Page or the viewer's own frame still does not.
- **Print from the viewer opens the standalone document once**, without the guest page and without switching that artifact to the old reader for the rest of the session.
- **Live cursors work in the artifact viewer.** Your own reading frame draws other readers' cursors and sends yours when you chose to be shown; the frame never makes you visible by itself, and a frame opened through a personal access token or an admin's view-as takes no part.
- **Slides and arrow keys work inside the viewer's frame**, on the home document and on Pages; the presenter starts only when the viewer asks for it.
- **A viewer frame opened through a personal access token is a read-only preview**: it is not counted as your read or visit.
