### Fixed

- Admin → Tables → access policy → Column masks builds a tiered mask as rows again, as the classic page did: each tier picks its groups from the instance's groups and what they see, tiers move up and down, and the first matching tier wins, instead of typing `Group=Reveal; …` into one cell.
