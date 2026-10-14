### Fixed

- Corporate memory checks now give a verdict for a proposal in any memory domain, including one shared only with a staff group. Before, only domains shared with Everyone were checked and every other proposal ended `unverified` / `audience_not_checkable`. The check session receives the proposal's own domains for that run only; the check runner's grants and group memberships are unchanged, and no person's session receives the candidate.
