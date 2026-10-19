### Added
- **People can refresh their own SharePoint access.** In the `document` read model, a person signed in with
  their Microsoft account gets a *SharePoint documents* section on their profile page with **Refresh my access**
  (also `agnes auth sharepoint-refresh`, `POST /api/me/sharepoint-access/membership-refresh`). It renews their Membership
  Snapshot now, so a group change in Microsoft Entra ID reaches the documents they can read within a minute.
  Once a minute per person; a second request gets `429` with `retry_after_seconds`. Audit record
  `sharepoint.membership_refresh_self`.

### Fixed
- **A new person no longer waits up to 15 minutes for their SharePoint documents after the first sign-in** (#4671).
  In the `document` read model, an Entra SSO sign-in whose Membership Snapshot is missing or due on schedule
  starts its refresh at once; the sign-in itself never waits for it. Audit record
  `sharepoint.membership_refresh_sign_in`. The `collection` read model is unchanged.
