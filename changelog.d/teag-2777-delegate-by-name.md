### Fixed
- **An agent can ask another agent by its name.** Delegation used to find the
  other agent only by its exact slug, so an agent asked to "run Email Master"
  guessed the slug, was refused and told the person an admin had to grant
  access. It now finds the agent by name, slug or id, including agents shared
  with the person. When no single agent matches, the agent gets the list of
  agents the person can use and may try again in the same turn. In chat the
  step now reads "Asking another agent", so it is no longer confused with a
  handoff.
