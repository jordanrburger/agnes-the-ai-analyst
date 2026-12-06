# settings-overview-outcomes

**Status:** accepted

**Rule:** A settings section that starts collapsed says in its summary what is saved in it, the value or state, never what the section is for; a problem a person can fix is visible without opening any section.

**Applies to:** every settings section that starts collapsed on a management or settings page, whether or not it has a summary yet, and the settings front page.

**Not for:** activity, history and usage sections, personal preferences, related-record lists, a pending form value that has not been saved, and a section that holds no saved value (instructions, a computed readout, a code browser, a one-off action) or sits on a read page.

**Why:** An owner needs to see the current audience, data identity or failing check before opening a form; equal-weight sections that only describe their purpose hide the next meaningful action. Reworded to be testable after an audit of every settings page (TEAG-3129).

**Enforcement:**

- spa: `SectionCard` keeps the summary (`meta`) visible while its body is folded. Guard: `web/src/patterns/ux-settings-overview-outcomes.test.ts` fails a section in `routes/` or `features/` that may start collapsed (`collapsible: 'closed'`, or a condition that can give `'closed'`, on a `DetailPage` section or a `SectionCard`) whose `meta` is missing, empty, empty in one state (a fixed label against an empty branch) or fixed text (a string, or JSX holding only text), unless its id names an activity, history or usage section (`RECORD_SECTION` in `web/src/patterns/ux-detectors/settings-overview-outcomes.ts`) or the section is listed in `web/ux-exemptions.json` under its file. An exempted section is `not-settings` (it holds no saved value: instructions, a related-record list, a computed readout); no `debt` section is left and the ceiling stays at zero. Artifact management (`features/artifact-detail/useSettingsSections.tsx`, and Spaces, Collaboration permissions (shown in the Sharing summary, which holds them), Webhooks and Watch in `useArtifactDetailPage.tsx`), the data app page (`features/data-app-detail/summaries.ts`, Alerts and Left menu included) and an MCP source's Advanced settings show saved values in their summaries; artifact management also promotes reach and validity problems above the collapsed settings.
- jinja: review only. Touched management pages distinguish saved summaries from pending form values and surface actionable problems outside collapsed forms.

**Known gaps:**

- A summary must not invent facts or expose information the caller cannot read; that stays a role-aware review.
- The guard sees that a summary is computed, not that it states the saved value; a computed sentence about the section's purpose passes and stays a review.
- A summary computed in a helper, or one that is empty only until its data loads (two saved states against an empty branch), can still be blank while loading or after a failed read; the guard sees only the expression.
- The data app page's Alerts and Left menu fall back to their purpose sentence while their read loads or after it fails, until a loading and failed summary is decided; Spaces shows no summary then.
- A section that starts open, and a problem hidden inside an open section, are not checked.
