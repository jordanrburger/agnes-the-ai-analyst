### Fixed
- **A directory import token can now be minted.** The **Mint token** dialog of a service account has the kind
  **Directory import**: pick one of the directory's sources, or type a new name, and the token can only refresh that
  source and its absences from a scheduled job. Until now the scope could be minted only through a route that refuses
  every token, so the CLI command in the guide never worked. See
  [Admin guide: the directory](/documentation/admin-directory#refresh-from-a-job).
