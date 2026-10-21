### Internal

- The chat WebSocket frame protocol (session stream, co-session join and status stream, both directions) is described by pydantic models in `app/chat/frames.py`, exported as `tests/snapshots/chat_frames.json` and generated into `web/src/api/chatFrames.d.ts` for the web client; CI fails when either is stale. Frames on the wire are unchanged.
