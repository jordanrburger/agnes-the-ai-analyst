### Fixed

- The agents, groups, users, service-accounts, chat-sessions and semantic-coverage lists no longer hold up every other request while they read the database, so pages that load several of them at once stop queuing behind each other.
