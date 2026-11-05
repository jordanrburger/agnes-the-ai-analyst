### Changed
- In Home's **Add numbers** dialog, metrics that can't be a number on Home no longer fill the gallery with disabled cards: they fold into one collapsed line, "N metrics can't be numbers on Home", that opens to list each with a short plain reason (no access, too slow, can't run as a query) instead of a raw query error. Behind the `home_semantic_metric_numbers` switch.
