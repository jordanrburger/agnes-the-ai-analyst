### Fixed

- **Agent builder:** an admin opening another person's agent that is not shared with them (`/agents/build?open=…`) is sent to that agent's row in Admin → Agents again, as before the builder moved to React, instead of getting a builder whose every save failed with "Admins may inspect but not modify another user's agent".
