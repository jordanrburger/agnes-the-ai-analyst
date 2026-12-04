### Added
- **`agnes_telemetry_everyone` shows which tools, skills, sub-agents and
  commands everyone uses.** Instances with `usage_visible_to_everyone` on now
  also share these telemetry columns with everyone who holds the agnes-usage
  package: `occurred_at`, `user_id`, `username`, `session_id`, `event_type`,
  `tool_name`, `skill_name`, `subagent_type`, `command_name`, `is_error`,
  `source`, `ref_id` and `model`. Working directories and friction tags are
  not shared, events from sessions their owner marked private are left out
  except your own, and `agnes_telemetry` stays your own events. Filter on
  `occurred_at`, for example the last 7 days.
