### Fixed
- `/first-time-setup` stays open on a fresh instance that has `SCHEDULER_API_TOKEN` set. The scheduler's service user no longer counts as the instance's first user, which matches the check `/auth/bootstrap` already makes.
