### Added
- **Agents get a live glass-bot avatar, behind the `agent_glass_avatars` switch (#5314, off
  by default).** Each named agent is a small bot drawn in the browser with its own colour
  and one of six shapes, picked so the owner's agents are easy to tell apart. Its face
  and motion show what it is doing (idle, thinking, working, needs you, failed, paused).
  In lists the bots stay calm, only blinking, and look around when the pointer comes
  near. Reduced motion keeps every bot still, and browsers without WebGL keep today's
  avatar. The owner changes colour and shape from Change look… in the agent's ⋯ menu on
  the agent page and in its conversation (`PUT /api/v1/agents/{id}/avatar`), or hands
  the choice back to Agnes (`DELETE`).
  Off, the avatar routes answer 404 and agents keep today's single-colour avatar.
  Choices are saved on Postgres-backed instances only (new table `agent_avatars`,
  migrations `0384_agent_avatars` and `0385_agent_avatar_shape`); on DuckDB the look is
  worked out on the fly and Change look is hidden.
