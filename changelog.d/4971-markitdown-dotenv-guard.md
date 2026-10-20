### Fixed
- **Document extraction no longer changes the server's environment.** Importing
  the document converter (`markitdown`) let its `magika` dependency load the
  nearest `.env` file above the Python packages into the process environment,
  which could bring back variables nobody set for the running process. Agnes
  now imports it with dotenv loading switched off for the import only, and the
  sync-map check refuses a direct `markitdown`/`magika` import anywhere else.
