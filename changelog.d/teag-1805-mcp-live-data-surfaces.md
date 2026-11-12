### Added
- **Reports can show numbers from the tools each reader is signed in to,
  such as Linear or GitHub, behind the `artifact_mcp_live_data` switch (off
  by default).** A report that shows each reader their own data calls an
  admin-approved, read-only tool as the reader, with the reader's own
  sign-in, and computes its numbers from the answer, so each reader sees only
  what the tool lets them see. The report's status bar says when the reader
  must connect the tool (with a link to connect it), has no access, when
  numbers may be incomplete, or when the report's daily call limit was
  reached; the Data panel lists the report's tool fetches. The API, the
  `agnes artifact create|update --queries` file and the MCP
  `artifact_create`/`artifact_update` tools take the bundle with fetches as
  one object. Admins turn it on in Instance settings and list the
  tools reports may call under **MCP tools reports may fetch from**. How it
  works, its limits and what it does not promise:
  [Artifacts](/documentation/artifacts) and the
  [admin guide](/documentation/admin-guide).
