### Internal

- `/chats` has a staged React head (served by the Jinja page until the flip batch), backed by the new typed `GET /api/chat/overview` payload; the Jinja page stays reachable at `/_legacy/chats`.
