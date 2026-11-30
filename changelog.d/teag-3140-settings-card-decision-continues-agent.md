### Changed
- **An agent always learns what happened to the settings cards it proposed, and carries on as soon as
  you decide one in the chat.** When you press **Apply change** or **Decline** on a settings card in
  the web chat, the chat tells the agent once it has finished answering, so it continues (or confirms
  the change) without you writing again; before, a card decided while the agent was still answering
  left its answer saying the change was waiting. The `settings_card_outcomes` switch is removed: the
  note about decided cards at the start of a turn, the withdraw action (`agent_settings_withdraw`) and
  the card rules in the agent's prompt are on for every instance.
