### Added
- **Agents get a live glass-bot avatar, behind the `agent_glass_avatars` switch (#5314, off
  by default).** Each named agent is a small bot drawn in the browser with its own colour
  and one of six shapes, plus an accessory that shows its role, chosen from its name,
  role, instructions and attached plugins and knowledge. Its face and motion show what it
  is doing (idle, thinking, working, needs you, failed, paused). In lists the bots stay
  still until the pointer comes near. Reduced motion keeps every bot still, and browsers
  without WebGL keep today's avatar. The owner changes colour and shape from Change
  look… (`PUT /api/v1/agents/{id}/avatar`) or hands the choice back to Agnes (`DELETE`).
  Off, the avatar routes answer 404 and agents keep today's single-colour avatar.
  Choices are saved on Postgres-backed instances only (new table `agent_avatars`,
  migrations `0382_agent_avatars` and `0383_agent_avatar_shape`); on DuckDB the look is
  worked out on the fly and Change look is hidden.
