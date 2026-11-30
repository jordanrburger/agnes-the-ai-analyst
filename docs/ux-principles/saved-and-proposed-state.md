# saved-and-proposed-state

**Status:** accepted

**Rule:** An editor that changes who can open or use something, or that offers an action on the saved result (copy link, open, run) while edits are pending, labels which values are saved, shows what saving will change, commits the whole change with one Save, and after a failed or partial save re-reads and says what is now in effect.

**Applies to:** sharing editors and dialogs, access policies, and grants edited as a draft; and any editor that offers an action on its saved result (copy link, open, run) while edits are pending.

**Not for:** a control that saves immediately (D50, D69), a toggle whose label states its own effect, a versioned draft (artifact editor, data app code, workflow diagram), and request or approval flows.

**Why:** An unsaved restriction must not look like effective protection, and a copied link still uses the saved access. Independent writes can partly succeed, so a generic failure must not imply that nothing changed. Narrowed after an audit of every editor found the real risk in access changes (TEAG-3129); the artifact sharing redesign is the reference.

**Enforcement:**

- spa: review only. The artifact sharing editor (`features/artifact-detail/SharingEditor.tsx`, `useArtifactSharing.ts`) labels saved access, previews access after saving while dirty, names the saved audience in Copy link feedback, and after a failed save re-reads and describes the actual state.
- jinja: review only. Touched draft-based editors label proposed values and do not present them as committed state.

**Known gaps:**

- Copy link in `features/share-dialog/ShareDialog.tsx` and `features/artifact-detail/ArtifactShareDialog.tsx` says only "Link copied" while sharing edits are pending; it does not name the saved audience.
- `ShareDialog.tsx` reports a failed save for non-artifact resources without re-reading state. When a draft agent gets a new grant it is two writes: the agent is marked ready before its grants are saved (removing grants alone is one write and leaves it a draft), and if the grant write fails the undo of that status change is not checked, so the agent can stay ready while the dialog says sharing failed.
- No guard: a shared copy-with-saved-access part would make one possible.
