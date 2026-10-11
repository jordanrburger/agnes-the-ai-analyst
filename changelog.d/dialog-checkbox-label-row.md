### Fixed
- **A checkbox in a dialog sits on one row with its label again.** In the
  React dialogs (`DialogShell`, `ConfirmAction`, `FormDialog`), the legacy
  `.modal-card label` rule stacked a design-system checkbox, radio or switch
  above its label text — visible in the admin users Artifact audience dialog.
  The dialog pattern now leaves those controls to the design system's own
  layout; the Jinja dialogs are unchanged.
