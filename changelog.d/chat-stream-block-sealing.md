### Fixed

- Web chat: a streaming answer no longer re-renders from the top on every tick. A markdown block that has closed is painted once and kept, and each tick re-renders only the open tail, so a long answer costs linear rather than quadratic parse work and the finished part of the bubble is never rebuilt while the rest streams in — no more scroll jumps, lost text selection or a sorted table snapping back mid-stream. Every path still goes through the same sanitizing renderer and the finished bubble is repainted whole at the end of the turn.

### Added

- `features.chat_stream_block_sealing` (`AGNES_CHAT_STREAM_BLOCK_SEALING`, on by default, editable in `/admin/server-config`): a kill switch that restores the previous whole-answer streaming painter, read per render so a flip reaches the next streamed answer without a reload.
- A frontend gate (`web/gates/chat-stream.spec.ts`) that replays a fixed long answer through the chat page's streaming painter and bounds the markdown parse amplification and DOM churn; the bounds only ever move down.
