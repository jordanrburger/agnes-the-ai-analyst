### Added
- **Full data access is a right a super admin grants.** While super admin mode
  is on, reading past a table's row policy or a document's SharePoint
  permission needs this right. A Content admin without it reads rows and
  documents like anyone else, and the hybrid query and the policy preview are
  refused with *full data access required*; they still see and manage every
  table and collection and still edit policies. Nobody holds the right without
  a grant, a super admin included, and the grant is the record. Only a
  membership an admin added counts: the right cannot be granted to a group
  whose members are written by a directory sync, a service account's job or
  provisioning, and such a membership does not give it. While super admin mode
  is off, admins read as before. See
  [Admin guide: access](/documentation/admin-access).

### Changed
- **BREAKING** **A Slack or Teams channel answer uses only data everyone on
  the instance can read.** In a channel thread the app reads only what the
  person who mentioned it can read and the Everyone group is granted. A table
  with a row policy and a SharePoint collection read by document permission
  are never used there. When a question needs such data, the app says so and
  offers a direct message. To keep data usable in channels, grant it to
  Everyone. A connector that works under a person's own sign-in is not used
  in a channel, and what the session is given when it starts (plugins, skills,
  table lists, saved workspace files) is limited the same way. Direct messages
  and `/agnes` are unchanged.
- **BREAKING** **A run started by an inbound trigger or an artifact watch
  reads and reports, and changes nothing else.** Approvals made in advance and
  approval levels do not apply to it: it cannot change settings, create
  schedules or agents, hand work to another agent, write memory, use web
  access or tools of outside servers, or spend from a wallet. A task it opened
  stays limited in its later runs, and a run that outside text did not start
  cannot take such a task over or read the text it holds. The limits hold on
  every engine, the in-process one included, and for model calls: the AI
  provider's own web search and fetch are refused. Such a run never uses the
  agent's computer; it runs in an ordinary sandbox without the computer's
  internet or shared disk. A question it asks waits for the owner and is not
  handed to the owner's backup or manager. It can still post to its owner's
  conversation, ask one of the owner's contacts and wait. Scheduled runs and
  **Run now** are unchanged. See [Agents](/documentation/agents).
- **An admin's read past a row policy or a document permission is marked in
  the audit log**, with the tables or the collections it touched, with super
  admin mode on or off. A workflow run owned by an admin is not marked
  yet.

### Fixed
- **An admin no longer finds another person's private files or private
  chats.** With super admin mode off, an admin's search and file reads leave
  out a collection that belongs to someone else and was never shared, such as
  a chat upload or a file saved to the Library. This holds on every admin
  path: the table made from such a file, its catalog profile and statistics,
  file preview and download, and the access lists, which no longer show its
  file names or description. An admin cannot grant or share such a collection,
  or a file in it, to themselves or anyone else. The admin transcript views,
  downloads, search, agent run transcripts and the live view withhold a chat
  that is marked private.
