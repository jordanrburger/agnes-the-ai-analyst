# saved-and-proposed-state

**Status:** proposed

**Rule:** An editor distinguishes saved state from proposed changes, previews the effect before saving, and reports the actual saved state after success or partial failure.

**Applies to:** draft-based settings editors, especially permission changes, public links and actions that copy or use the saved result while edits are pending.

**Not for:** a control that explicitly saves immediately, read-only views, or an editor whose draft is itself the saved resource.

**Why:** An unsaved restriction must not look like effective protection. A copied link still uses saved access. Independent writes can partly succeed, so a generic failure message must not imply that nothing changed. The artifact sharing design applies this distinction; adoption across other editors remains a proposal.

**Enforcement:**

- spa: review only. The artifact sharing sidebar describes saved access; a dirty form previews access after saving. Copy feedback identifies the saved audience, and a failed save refreshes and describes actual state while retaining requested edits.
- jinja: review only. Touched draft-based editors must label proposed values and avoid presenting them as committed state.

**Known gaps:**

- Other resource sharing dialogs and settings areas have not been audited against this proposed rule.
- A successful save in one section is not proof that another section or request was saved. Existing mutation-feedback covers reporting an action's outcome; this rule additionally distinguishes its saved and proposed values.
