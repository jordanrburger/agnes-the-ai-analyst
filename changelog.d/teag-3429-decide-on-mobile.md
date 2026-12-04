### Added
- **Approve or deny from an iPhone notification, for a small set of reversible
  personal actions.** Only requests on the server's allowlist of actions that stay
  inside the product and can be undone (creating a data app draft, remembering a
  personal note, following, snoozing, marking a notification read), classified
  from the full request whether or not approval levels are switched on, get the
  `AGNES_APPROVAL` category and `actions: "decide"`, so an app that registered the
  `approval_actions_v1` capability offers **Approve** and **Deny** (the phone must
  be unlocked). Every other approval and every question opens the app as before.
  The answer goes to the server the notification came from, and a failed or late
  answer asks you to open the app and check, without retrying. On such an app the
  approval notification names the action in a line the server writes itself,
  never the agent's reason or a title. Approval cards carry `decidable`, and the
  card in the app shows the agent, the tool, what will happen and why.
- **Ask from anywhere on iPhone.** A round button on Home, Team and Artifacts,
  and a toolbar button in the reader, opens a short message box that starts a
  new topic with your default agent on **Send**; from an artifact, even one
  saved for offline reading, it carries the artifact's reader link. If the
  connection drops while the topic is being started, the app asks you to check
  Team instead of starting a second one.
- **Dictate messages in Czech or English in the iPhone app.** A microphone next
  to the message box and in the Ask box turns speech into text as you talk,
  keeps what you typed, and never sends on its own or answers an approval or
  question card. Only one dictation runs at a time. Speech is recognised on the
  iPhone when it can; when it cannot for the chosen language, the app asks once
  whether to use Apple's servers. The language is chosen in More. See
  [the iPhone app](/documentation/iphone-app).

### Changed
- **The iPhone app opens on Home, with three tabs: Home, Team and Artifacts.**
  Home shows the first three items that need you (with **Show all** for the
  full list, which alone clears the badge), up to four monitored indicators
  with their change, source and age (or your Home pins when indicator
  monitoring is off), new findings in one line each, and today's meetings and
  issues with a short brief on request. Each part loads on its own, survives a
  lost connection with its last values and is removed from the phone on
  sign-out. Apps and More move to Home's menu.
- **Face ID moves from opening a notification to approving a risky request.**
  Opening a needs-you notification on the iPhone no longer asks for Face ID.
  Approving in the app takes one tap only for the product's own read-only
  actions and the reversible personal actions that can be approved from the
  notification; everything else, including shell commands, file changes, tools
  from other services and anything unclassified, asks for Face ID first. Approval cards
  carry `owner_check` for this, separate from `decidable`, which only governs
  the notification.
- **Answers to messages sent from the iPhone fit one phone screen.** The number
  or verdict comes first in one or two sentences, with at most one chart, a
  table cut to its top three rows, at most three suggested actions, and the
  source and age of the data; a long answer goes into an artifact with a short
  summary and the link. Only that message's answer changes: messages sent from
  the web in the same conversation are answered as before. The chat stream's
  `user_msg` frame and `POST /api/v1/sessions/{id}/messages` take an optional
  `presentation: "mobile"`; other values are ignored.

### Fixed
- **`agnes admin cards report` now shows which client answered an approval
  that was waiting after its turn ended.** Answers to such approvals, and the
  same answers forwarded between servers, were counted as answered from
  `unknown`; they now carry iPhone, macOS, web or the command line like every
  other answer. Only the answer that reached the agent is counted; a failed or
  losing attempt never sets the client.
