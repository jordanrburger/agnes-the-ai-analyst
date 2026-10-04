### Changed

- The `/wallet` pages share a persistent header that says whether the wallet holds real or test funds, on which network, whether it is active or frozen, and how recently reconciliation ran. People who can control the wallet freeze and unfreeze it from that header: freezing asks for a reason, shows the Remaining Exposure before the action and what changed after it.
- Banners above every wallet section say who froze the wallet, when and why, and list live conditions (low balance, halted or delayed reconciliation, overdue settlement, unexplained outflow) with the urgent ones first and a link to the next step; the halted banner resumes reconciliation in place.
