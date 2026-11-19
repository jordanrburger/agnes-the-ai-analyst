### Fixed
- **A chat no longer tells an admin they are not an admin.** `whoami` and
  `server_info` in a chat now report `person_is_admin` beside `is_admin`, and
  `agnes whoami` in the chat sandbox says the chat acts without your admin
  rights. A refused request in an admin's chat (an admin page, or a feature
  such as Build apps that only the admin role enables) now says the chat acted
  without your admin rights and that you make the change in the web app,
  instead of "not enabled for your account".

### Added
- **Admin reads in your own web chat (rollout switch `chat_admin_reads`, off by
  default).** With it on, an admin's own single-person web chat reads with the
  admin's rights: the `agnes` command in the chat and the chat's tools agree,
  `whoami` reports the chat as admin, and the admin tools marked read-only are
  listed. Changes that need admin rights are still refused from every chat.
  Shared conversations, agent conversations other than your own unrestricted
  agent, delegated and workflow conversations, and Slack or Teams
  conversations are unchanged. Each tool call's audit row now names its chat
  session. See [People, groups and access](/documentation/admin-access).
