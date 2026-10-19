### Added
- **A native iPhone app for talking to your agents.** `clients/ios` builds the
  Agnes iPhone app (iOS 17+): sign in to your instance through the browser,
  see your agents with unread marks, open an agent's main conversation or one
  of its topics, start a new topic, send a message and watch the answer stream
  in with tool steps folded, answer approval and question cards inline, and
  stop a running answer. It reuses the shared `AgnesCore` library and the same
  WebSocket the web chat uses. Build and device-install steps are in
  `clients/ios/README.md`; the user guide page is
  `/documentation/iphone-app`.
