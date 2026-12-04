### Added
- **Agnes generates a SharePoint connection's certificate, so the private key
  never leaves the server.** The connect wizard's new default credential,
  **Generate certificate**, creates the key pair on the server, keeps the
  private key write-only in the connection's vault slot and offers only the
  public `.cer` to download for the client's IT, with its SHA-1 thumbprint.
  **Generate certificate only** works before the tenant and client IDs are
  known. A connection's Credential settings can generate a replacement (with a
  confirmation, since the connection stops working until IT uploads it) and
  download the current certificate again. **Upload certificate** stays for
  clients who bring their own. CLI: `agnes admin sharepoint certificate
  generate <connection-id>` and `... certificate download <connection-id>`;
  REST: `POST
  /api/admin/sharepoint/connections/{id}/certificate`. Guide:
  [/documentation/admin-sharepoint](/documentation/admin-sharepoint).
