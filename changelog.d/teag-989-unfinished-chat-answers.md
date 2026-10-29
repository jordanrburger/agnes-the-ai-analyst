### Added
- Product events record a chat answer that never finished: with the `product_events_unfinished_turns` switch on, a turn still unanswered after 30 minutes gets `chat.answer_ended` with outcome `not_answered`, and a late real answer replaces it.
- `chat.answer_ended` carries `first_token_ms`, and `chat.message_sent` carries `turn_id`, so a message can be joined to its answer.
