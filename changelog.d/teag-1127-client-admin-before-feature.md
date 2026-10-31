### Fixed
- **With client navigation on (`spa_client_navigation`), a person who is not an
  admin now gets the "no access" state on every admin page, also when that
  page's feature is switched off**, as a reload of it does. In-app navigation
  used to check the feature switch first, so a non-admin was sent home or shown
  "Page not found" for a switched-off admin page, which told them which features
  were off.
