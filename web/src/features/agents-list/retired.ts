type Switches = { agent_builder_retired?: boolean; agent_chat_setup?: boolean } | undefined

export const builderRetiredIn = (switches: Switches): boolean =>
  Boolean(switches?.agent_builder_retired && switches?.agent_chat_setup)
