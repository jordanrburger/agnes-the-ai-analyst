### Fixed

- A large file attached to the first message of a conversation that moves to another agent now reaches the new conversation's sandbox. `POST /api/chat/sessions` takes `attach_upload_ids` and attaches those uploads before the conversation opens, instead of after it, where files above the per-turn upload cap could not be delivered.
