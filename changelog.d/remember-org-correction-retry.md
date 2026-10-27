### Fixed
- **Correcting an organization Memory Item in chat now reaches a reviewer.**
  When the assistant tried to replace an organization item with `remember`,
  the `invalid_organization_note` refusal reached it without guidance and the
  assistant told the user only an admin could fix it. That refusal now carries
  a `hint` saying to suggest the corrected fact for everyone without
  `replaces`, the tool's description says the same, and the chat memory rules
  allow exactly that one retry. The correction then goes through the usual
  proposal and contradiction path.
- The `remember` tool (chat and laptop sessions) now returns the `hint` of
  any refusal that has one, as the HTTP routes already did, for example
  `no_agent`, `repository_derived_note` and `organization_scope_unavailable`.
