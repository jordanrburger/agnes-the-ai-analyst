### Added

- **"Shared with you" on the Agents page.** Agents colleagues shared with you
  get their own band between your ready agents and your drafts, instead of
  mixing in with your own. Each card says who built it and which of your
  groups gave you access ("Dana Novak · via Sales Ops", "shared with
  everyone"), marks a shared draft "Draft · may still change", and shows Chat
  only when you can chat. Someone else's draft never lands in your Drafts.
- **A read-only About page for agents shared with you.** Opening a shared
  agent no longer drops you into a builder whose edits were silently thrown
  away. The page says who shared it and through which group, that only the
  owner can change it, what it does, and what it answers with: the owner's
  access, limited to what they attached, naming only what you can see
  yourself and counting the rest. It warns when a connection acts as the
  owner, when some of its tools aren't available to you, when it's a draft,
  when the owner's account is deactivated, and when chat is off. Preview and
  Chat start from it.
- **Shared agents in the chat agent picker**, under "Shared with you" with the
  owner's name. The chat header for a shared agent reads "Dana Novak's agent ·
  via Sales Ops · About" and flags tools you can't use.
- **"Agent shared with you" notification** for members of a named group when
  an agent is shared with it (approved request, Access page grant or an
  admin's share). The row leads with the agent's name and says "Shared with
  you via Sales Ops · Dana Novak", or "· added by <admin>" when an admin
  added the group directly.
  Not sent for Everyone shares, removals or people who already had the agent.
- **Chat says whose access a shared agent answers with.** Under someone
  else's agent the generic "reads only what you can already reach" line is
  replaced by "Answers with Dana's access, limited to what they attached." or,
  for an open-ended agent, "Answers with everything Dana can reach, including
  data you can't open yourself."
- **Open-ended agents are called out on the About page.** A callout at the top
  of the reach block says the agent can use anything its owner can reach now
  or later, and connections that act as the owner are listed in one warning.
- `GET /api/v1/agents/{id}/reach`: what an agent can reach, phrased for the
  caller. Shared rows in `GET /api/v1/agents` carry `card.ownership.via_groups`,
  `via_everyone` and `owner_active`.

### Changed

- Profile → Effective access shows names instead of ids for what you can see,
  and links each agent to its page.
- Preview no longer tells someone using a shared agent that their work is
  saved.
- Chat-off wording is the same on the Agents list, the About page and Preview,
  and an agent card (yours or shared) shows Chat only when you can chat.
- For someone using an agent they don't own (not an admin), `GET /api/v1/agents`
  and `GET /api/v1/agents/{id}` return empty `knowledge`, `plugins` and
  `connections`, mark the row `attachments_withheld: true`, keep
  `sign_in_modes` only for connections they can see, and omit `scope`, so the
  ids of what the owner attached are no longer exposed. Owners and admins are
  unchanged.
- An owner's voice Call stays on an agent card when web chat is switched off
  but the person still has chat access.
- A notification whose inbox entry already exists (same event) no longer pops
  up live a second time.

- A shared agent whose owner is deactivated says so: the About page shows a
  neutral note ("... is paused until an admin reassigns or removes it") and
  chat shows the same instead of a trust line. Recipients are not notified
  about agents whose owner is deactivated.

### Internal

- `get_info_by_ids` returns `active` on both backends.
- **A paused agent no longer looks usable.** When the owner's account is
  deactivated, the About page shows a "Paused" pill with Chat disabled, the
  card shows a muted "Paused" label instead of Chat, and the chat composer and
  Send button are disabled with the paused line as the reason.
- **Clearer reach wording.** An open-ended agent's heading no longer says
  "limited to" above the open-ended note, and an agent with nothing attached
  says "Nothing is attached yet, so it can't read data" on About and in chat.
