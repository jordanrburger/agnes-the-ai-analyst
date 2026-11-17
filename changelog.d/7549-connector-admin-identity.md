### Changed
- **An admin who posts through an Issue Connector is now matched to their account.** Their report is theirs, with
  their email, and shows in their own list. What the connector does in their name still uses only the rights of a
  non-admin: no admin right applies and the Admin group does not make them a responder, so a connector can never act
  as an admin. Behind the `issue_connectors` switch.
