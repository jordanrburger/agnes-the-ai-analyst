### Fixed
- **"Check again" on an MCP source's edit page no longer switches off the tools
  the source already has.** A re-probe rebuilt every switch from the server's
  read-only hints, so on a server that sends none every registered tool went Off
  and Save then disabled them. A registered tool now keeps its switch, a tool new
  to the source still arrives off unless the server marks it read-only, and a
  registered tool the server no longer lists is left alone by Save instead of
  being disabled without being on screen.
- **Registering a tool the source already has updates that row.** The register
  form on an MCP source's page sent every tool under `<source>__<name>`, so
  re-registering a row the page had made failed with `tool_id_exists`, and a row
  registered another way (the `agnes admin mcp` CLI, the API) got a second row for
  the same upstream tool. It now updates the existing row in place.
- **Publish apps no longer offers a disabled lister.** A read through a disabled
  tool runs nothing and reported a source with no apps; such a tool is no longer
  offered as the one that lists them.
