### Fixed

- Server settings refuse out-of-range values with 422 instead of saving a value the runtime then clamps or ignores: `company_decisions.bundle_token_budget` and `request_file_per_minute`, `agent_conversations.*`, `autonomous_agent.*`, the numeric `session_analysis.clustering.*` and `session_analysis.taxonomy.*` keys, and the numeric `personal_agent.*` keys. `personal_agent.default_digest_time` must be a time from 00:00 to 23:59 and `personal_agent.default_timezone` an IANA time zone.
