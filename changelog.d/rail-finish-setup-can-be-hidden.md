### Fixed

- **An admin can put the sidebar's "Finish setup" row away again.** The row
  had no dismissal, on the assumption that it leaves on its own once setup is
  complete — but its last step reads done only while no table is outside a
  data package, no package is unshared and no account is without access, so
  on an instance in everyday use it stayed at "1 left" for every admin with
  nothing to click that would clear it. The panel now ends with **Hide setup
  steps**, which hides the row in this browser and changes nothing about the
  instance; **Show setup steps** in the Help menu brings it back. The full
  checklist is on `/admin` either way.
