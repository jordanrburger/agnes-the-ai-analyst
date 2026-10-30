### Changed
- Editing an MCP source in the builder (`/admin/mcp-sources/{id}/edit`), a
  content system's page (`/artifacts/content-systems/{ref}`) and the debug
  gallery of chat error messages (`/_debug/error-surfaces`) are now React
  pages. The edit builder opens on the source as stored and saves only what
  changed; the content-system page keeps its worked example, guide, showcase
  and "Show structure" switch; the gallery renders from the copy the React
  chat uses.

### Internal
- Their Jinja handlers, templates and page-only scripts (`mcp_builder.js`,
  `linked_apps_panel.js`, `artifacts_content_systems.js`, and `chat_errors.js` and
  `chat.css`, which only the old gallery still loaded, and the Jinja builder
  shell `builder_shell.js`, `builder.css`, `markdown.css` and `base_index.html`,
  which only the old MCP builder still loaded) are deleted, with the
  tests that drove those scripts. New typed `GET /api/content-systems/{ref}/page`
  feeds the content-system page. Opening the edit builder for a source that
  belongs to a Purchased Access now answers `403` from the shell (was `409`).
