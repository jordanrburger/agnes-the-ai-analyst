### Changed
- `/admin/contribute-skill` now renders in the React app. Publishing, the
  success link and removal work as before; a removal is now confirmed in a
  dialog. The manual "Paste from clipboard" button is gone — paste with ⌘V /
  Ctrl+V, or arrive with `?prefill=1` or a `#skill=` link, which still fill the
  form. While `features.contribute_skill_enabled` is off the page redirects
  home.
