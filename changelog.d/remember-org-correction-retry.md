### Fixed
- **Correcting a company memory item in chat now reaches a reviewer.** When the
  assistant tried to replace an organization item with `remember`, the
  `invalid_organization_note` refusal reached it without a hint and the
  assistant told the user only an admin could fix it. The refusal now carries
  a `hint` (also over MCP and the laptop path) that says to suggest the
  corrected fact for everyone without `replaces`, the tool's description says
  the same, and the chat memory rules allow that one retry. The correction then
  goes through the usual proposal and contradiction path.
