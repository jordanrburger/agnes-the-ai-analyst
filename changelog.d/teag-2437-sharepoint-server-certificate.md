### Fixed
- **The SharePoint connect wizard offers "Server certificate" only where the server has one.**
  On instances whose environment holds no SharePoint certificate (most hosted instances, where the
  certificate is uploaded to the connection instead) the option used to save a connection that then
  failed at Test or on the first crawl; it is now left out of the credential list.
