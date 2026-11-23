### Fixed
- **The SharePoint connect wizard can finish a connection that has no tenant ID or client ID.**
  A connection created through the API with an empty config used to open the Scope step with a
  misleading "No certificate configured yet" error and no way to fix it. Choosing it under
  "Continue an existing connection" now asks for the two IDs and saves them to that connection,
  keeping the stored certificate; a connection with missing IDs is reported by its missing fields.
