### Fixed
- **A workflow that only sends email no longer needs a reply address.** A workflow with `email.send` but no
  `email.find_replies` used to be blocked by readiness while `workflows.email_reply_address_template` was unset.
  Now its emails go out without a reply address and without the line about replies: Reply-To is the sender
  alone, so replies reach the sender and Agnes does not receive them, and readiness says so. A template that is
  set but invalid is still red, and a workflow that reads replies still needs the template, the trusted mail
  server id and the reply mailbox.
