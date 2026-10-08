### Added
- The Kai agent engine's E2B API key can be stored in the secrets vault: admins set, check and clear it through `/api/admin/kai/e2b-key` (the value is never returned or audited), and `python -m scripts.kai_e2b_key get|set` reads and writes it inside the container.
