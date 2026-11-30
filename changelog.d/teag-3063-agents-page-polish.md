### Fixed
- **The Agents page loads in place.** The agent list, the conversation and the agent panel
  stand in their final columns from the first frame, each with a skeleton shaped like what
  loads there; the list appears once in its final order, the conversation appears at once
  with its header, history and composer, and the panel shows all its cards together instead
  of pushing each other down.
- **Agents page layout polish.** The three columns line up, the conversation header, messages
  and composer share one column on wide screens, the panel docks only from 1440px wide and
  opens as a narrower sheet below that, a problem already shown in the conversation is not
  repeated in a note above it, long names and previews show in full on hover, a running
  agent shows its spinner in the list, and list rows keep one height and their status mark
  on hover.
- **Agents on phones and tablets.** Back sits in the conversation header row, the composer
  stays on screen in landscape, the composer no longer grabs focus (and the keyboard) when
  a conversation opens on a touch screen, controls have 44px touch targets, and the
  browser's Back closes the agent panel sheet before leaving the conversation.
