### Changed
- **Comment and agent-sharing emails use the shared email layout.** Mention
  and reply emails show the comment as a quote with the author's name, under
  the same frame and footer as the other emails. The reply email still points
  to the comment setting on your profile.
- **Agent and template sharing decisions are easier to read.** An approval
  says who can use the agent now. A decline quotes the admin's reason. A
  request that closed because access already existed no longer says "was
  declined".
- **The workflow email footer says where replies go only when they are
  routed back.** It reads "Sent by a workflow in {instance} on behalf of
  {name}.", and adds "Replies go to {name} and to {instance}." only when the
  email carries a reply address: the workflow reads replies, or the instance
  routes every workflow reply to its mailbox. Workflow emails stay plain text.
- **Every email leads with the message and shows what it is about.** The
  heading comes first, then one compact row with the thing the email is about:
  a document preview for a shared artifact, the person's avatar, email and
  message for an access request or ownership offer, a calendar tile for
  reminders, and the agent's own glass avatar for agent sharing decisions.
  The main button stays above the fold on a small phone. Buttons stack full
  width on phones, the inbox preview text is set on purpose, and dark mode
  covers Apple Mail, iOS and Outlook.com.
