### Internal
- Typed the four remaining untyped `/api/v1/agents` routes the agent-runtime
  and agent-schedules surfaces expose — `GET .../runs`, `GET .../runs/{run_id}`,
  `POST .../runs/{run_id}/acknowledge` and `PATCH .../schedules/{schedule_id}` —
  with `response_model`s (`AgentRunListOut`, `AgentRunDetailOut`, `AgentRunOut`,
  `ScheduleOut`), shrinking the untyped-route ratchet with no change to the
  wire payload.
