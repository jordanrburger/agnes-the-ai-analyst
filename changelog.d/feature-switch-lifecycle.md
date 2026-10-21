### Internal
- Every switch in the registry now declares a lifecycle `purpose` (`rollout`, `kill` or `config`). A rollout switch carries its introduction date and tracking issue, and a weekly job reports rollout switches whose default has been on for more than 30 days.
