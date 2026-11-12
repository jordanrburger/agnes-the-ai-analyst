### Added
- **Choose the model in the chat message box.** With the `copilot_model_choice` rollout switch on and models
  listed in `chat.copilot.choice.models`, the web chat composer shows the conversation's model next to Send. A
  person picks one of the allowed models or *Automatic*, before the first message or between messages. Changing
  the model while the provider still holds the conversation cached (five minutes after the last answer) asks
  first and says that the next message will send the whole conversation again at full price. The control is
  disabled while an answer is being written, and a conversation whose agent pins a model shows that model with no
  choice. `GET /api/v1/agents?view=picker` rows carry the agent's pinned `model`.
