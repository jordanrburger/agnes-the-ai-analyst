### Changed
- **SharePoint change notifications reach a walked drive directly.** A notification for a drive whose permissions have been
  read bumps the drive's change generation and queues its permission and content updates instead of a full corpus
  extraction; its Graph subscription is re-created once with security notifications on. Other drives behave as before.
- **A walked SharePoint connection keeps its webhook secret in the vault.** Rotating it (`POST …/webhook`,
  `agnes admin sharepoint webhook-secret rotate`) no longer returns the secret for such a connection;
  `agnes admin sharepoint webhook-secret status|delete` and `GET`/`DELETE …/webhook/secret` show whether it is set and remove it.
