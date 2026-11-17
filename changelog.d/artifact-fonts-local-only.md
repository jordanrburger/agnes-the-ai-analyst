### Changed
- Artifact fonts are local only. A design system's `fonts` list now accepts only Agnes's bundled stylesheet `/_static/fonts/fonts.css`; any other link, a Google Fonts stylesheet included, is refused with a `422` finding that explains the reader blocks external font stylesheets to keep readers' IP addresses away from third parties. Such a link never loaded in an artifact anyway. Design-system versions saved earlier with one keep rendering as before. The artifact-publisher skill (1.12.18) and the Artifacts help page list the bundled families (nine on every instance, twelve more where the browser editor is on) and how to embed an own font as a `data:` URI.

### Removed
- The `artifacts.design_systems.font_hosts` and `artifacts.design_systems.max_font_links` settings; a value left in `instance.yaml` is ignored.
