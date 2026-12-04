### Added
- **Agnes generates a SharePoint connection's certificate, so the private key
  never leaves the server.** The connect wizard's new default credential,
  **Generate certificate**, creates the key pair on the server, keeps the
  private key write-only in the connection's vault slot and downloads only the
  public `.cer` (named after the connection) for the client's IT, with its
  SHA-1 thumbprint. Leaving the tenant and client IDs empty generates the
  certificate before they are known. A connection's Credential settings now
  lead with generating a replacement (with a confirmation, since the
  connection stops working until IT uploads it), download the current
  certificate again, and still take an uploaded one. **Upload certificate**
  stays for clients who bring their own. CLI: `agnes admin sharepoint
  certificate generate <connection-id>` and `... certificate download
  <connection-id>`; REST: `POST
  /api/admin/sharepoint/connections/{id}/certificate`. Guide:
  [/documentation/admin-sharepoint](/documentation/admin-sharepoint).
