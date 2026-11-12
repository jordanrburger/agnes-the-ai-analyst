### Changed
- **Which model does what, in the AI area of Instance settings.** Behind the
  `ai_settings_redesign` rollout switch, the AI area shows under its list of
  providers the model for Agnes's own work (the former **AI model**) and the
  model for chat. On the Copilot chat engine chat's model settings move there
  from **Server & operations** as pickers: **Model for chat** with
  *Automatic* first, and a **Chat models** group with the model for agent
  runs, the three tiers, the reasoning efforts, **Models people can choose**
  and the two switches. Each picker offers only the models chat can run, and
  shows the others greyed out with the switch to turn on. On the other chat
  engines one line says which model chat runs on and who sets it. The area's
  summary names what Agnes's own work and chat run on.
  `GET /api/admin/server-config/overview` returns the chat models as `ai_chat`
  while the switch is on. Config keys and how calls run do not change. See
  [Instance settings](/documentation/admin-guide#ai-providers-in-one-list).
