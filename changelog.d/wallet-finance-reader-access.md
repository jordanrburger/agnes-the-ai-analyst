### Added
- **Finance Reader access to the Agent Wallet.** The Agent Wallet resource in
  `/admin/access` gains a second grantable item, `finance-read`: a group
  granted it may open the wallet page and read and export its records, but
  cannot use any control (freezes, allowances, merchant limits, mandate
  revocation). Finance Readers do not receive wallet notices; those still go
  to holders of the manager grant and admins. Restricted sessions and agent
  credentials stay bounded by their own scope.
