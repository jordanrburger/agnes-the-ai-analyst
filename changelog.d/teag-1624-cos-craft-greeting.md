### Added
- **The Chief of Staff makes better agents from one sentence.** Behind
  `agent_chat_setup`, its profile carries a short craft for making an agent:
  look at what exists first, ask at most one question, name it from the job,
  write the job in second person, attach only what the job needs and add the
  schedules it implies. `POST /api/v1/conversational-agents` and the
  `create_agent_from_conversation` tool accept a `greeting`: an agent made
  with its job and its check before acting opens with that greeting and asks
  no setup questions; when only the check is open, the greeting leads it.
