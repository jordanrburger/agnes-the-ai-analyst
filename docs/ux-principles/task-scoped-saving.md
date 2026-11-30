# task-scoped-saving

**Status:** retired

**Retired:** Its one-Save clause moved into saved-and-proposed-state, the only place it matters (sharing and access); its completion-message half is mutation-feedback and D67 (TEAG-3129).

**Rule:** A settings task has one clearly scoped save action, and its completion message describes the user's result rather than the storage operations used to produce it.

**Applies to:** settings surfaces in which a person edits one coherent result, such as an artifact's audience and recipient roles.

**Not for:** independent tasks on a settings overview, immediate row actions, or a deliberately separate destructive operation with its own confirmation.

**Why:** A single sharing task previously exposed separate saves for groups, people and links, followed by an ambiguous Done button. The artifact sharing redesign saves the requested result once while preserving truthful partial-failure feedback. This is a proposed rule for future settings work, not a requirement to combine every form on a page.

**Enforcement:**

- spa: review only. The artifact sharing task has one Save sharing action and an explicit Cancel; recipients and audience are staged together. Existing settings components remain unchanged.
- jinja: review only. A touched form should name what its save commits; unrelated forms need not share a save action.

**Known gaps:**

- Generic resource sharing dialogs and other multi-form settings have not been audited for task boundaries.
- Multiple backend requests do not become an atomic transaction because the UI has one save action. A partial result must be shown under saved-and-proposed-state.
