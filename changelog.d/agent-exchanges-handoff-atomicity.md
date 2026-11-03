### Fixed
- **An agent answer asked for while its owner required approval is no longer sent unapproved when the
  owner switches to answering alone mid-answer.** `channel_reply_send` now checks the approval mode in
  the same transaction that marks the answer sent, and an exchange keeps the approval mode it was
  asked under; `approval_required` comes back unless both allow answering alone, so the agent
  proposes the answer instead (`agent_exchanges` switch).
- **A refused `channel_thread_wait` or ask no longer leaves a thread watch behind.** When the task
  cannot wait (the run is cancelling, the agent is paused, the topic is closed), the watch created for
  that wait is closed, so a later reply in the thread cannot resume the task; a reply to a question
  that was already posted reaches the owner's conversation instead (`agent_exchanges` switch).
- **A handoff from an unattended run that fails to start no longer strands the run on a waiting
  task.** The task bound for the wait is cancelled, released from the run and its topic closed, so the
  run continues as before (`agent_handoffs` switch).
