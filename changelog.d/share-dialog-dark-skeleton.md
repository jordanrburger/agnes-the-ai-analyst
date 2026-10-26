### Fixed
- **The Share dialog's loading skeleton follows the dark theme.** While the
  dialog fetched the groups and the current sharing state it drew light-grey
  placeholder bars on a dark modal, because the dark skeleton colour applied
  only inside the SPA mount and its portal container and a dialog is rendered
  outside both. The override now reaches every design-system root, so any
  dialog or popover that loads shows a skeleton in the theme's own colour.
