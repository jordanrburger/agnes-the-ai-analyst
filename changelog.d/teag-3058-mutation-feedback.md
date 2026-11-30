### Changed
- **Actions confirm their success.** An action whose result is not visible where you are (a dialog closes, the change lands elsewhere, the page reloads) now shows a short success message, such as "Annotation saved." or "Note deleted."; an action whose result appears on the screen shows no extra message. Every action in the web app now declares one or the other.

### Removed
- **The `features.mutation_success_toast` switch.** Success messages always show. A `features.mutation_success_toast` key left in an instance's configuration is ignored and may be deleted.
