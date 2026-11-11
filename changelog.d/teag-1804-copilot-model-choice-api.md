### Added
- **A person can hold a Copilot conversation to a model an admin allowed.** Behind the new `copilot_model_choice`
  rollout switch, `chat.copilot.choice.models` lists the models people may choose (Claude models and models a
  named provider serves to chat). `PUT /api/chat/sessions/{chat_id}/model` sets or clears the choice of a web
  conversation, `POST /api/chat/sessions` takes it on creation, `GET /api/chat/models` lists the choices and
  `agnes chat sessions model` does all three from a terminal. A conversation with a chosen model runs on it as one
  fixed model, like an agent that pins it, from its next message, and the broker refuses its model calls for any
  other model. An agent's pinned model still wins (`409 model_choice_locked`), and a change is refused while a
  reply is running (`409 turn_in_progress`). The conversation list reports `model` and `agent_model`. The picker
  in the web composer follows in its own change. See `docs/cloud-chat.md`, section *A person's model choice
  (Copilot engine)*.
