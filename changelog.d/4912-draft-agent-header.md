### Fixed
- **A draft agent opened on `/agents` always shows its header** with Share
  and More actions, so Edit agent and Mark ready stay reachable. The chat
  frame did not recognise the owner's own drafts, so every open started a new
  empty chat with the agent; after a few opens the open-chat limit refused the
  next one and the frame fell back to plain Agnes with no header. Opening a
  draft now reopens its conversation, or waits for the first message, like a
  ready agent.
