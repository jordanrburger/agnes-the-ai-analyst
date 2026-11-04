### Fixed
- **An admin's chat agent, MCP connector and default CLI token no longer reach
  other people's private artifacts.** A `surface='stack'` credential (the token
  `agnes auth login` stores, the chat sandbox, an MCP connector, an
  `X-StorageApi-Token`) could read, comment on and change any artifact, list them
  all with `view=instance`, share them to everyone, list every access request
  and approve its own. Admins on those credentials are now treated like any other
  person: someone else's private artifact answers `404`, `view=instance` answers
  `403 admin_required`, and `agnes artifact review` shows only artifacts they can
  read, though `require_admin` routes such as approving a review still work. A
  chat about an artifact not shared with you is refused when it opens, even from
  the browser, because its agent could not read it. A browser session, a regular
  personal token and `agnes init --as-admin` keep the Admin level.
