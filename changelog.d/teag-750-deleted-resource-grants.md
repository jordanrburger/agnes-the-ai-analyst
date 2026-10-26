### Fixed
- **Deleting an MCP server, a semantic model or a design system, or purging an artifact, now removes its group
  grants.** Before, the grants stayed behind and the Access page listed them under a bare id and counted them in
  each group's total. Turning a source connection's chat tools off now also drops the derived MCP server's grants,
  so turning them back on starts from the default instead of restoring the old ones. A migration removes the grants
  already left behind by earlier deletes.
